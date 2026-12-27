"""One decision loop for simulation and real traffic."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from .config import Profile, Target


@dataclass(frozen=True)
class Reply:
    outcome: int | str
    text: str = ""


def request_for(target: Target, message: str, system: str):
    if target.protocol == "chat":
        messages = [{"role": "user", "content": message}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        return (
            target.base_url + "/chat/completions",
            {"Authorization": "Bearer " + target.key},
            {"model": target.model, "messages": messages},
        )
    body = {"contents": [{"role": "user", "parts": [{"text": message}]}]}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return (
        f"{target.base_url}/models/{target.model}:generateContent",
        {"x-goog-api-key": target.key},
        body,
    )


def parse(target: Target, content: bytes) -> Reply:
    try:
        data = json.loads(content)
        if target.protocol == "chat":
            text = data["choices"][0]["message"]["content"]
        else:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
        if isinstance(text, str) and text.strip():
            text.encode("utf-8")
            return Reply(200, text)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        pass
    # An empty response may be a refusal. Never replay it elsewhere.
    return Reply("invalid_response")


async def send(client: httpx.AsyncClient, target: Target, message: str, system: str) -> Reply:
    url, headers, body = request_for(target, message, system)
    try:
        headers["Accept-Encoding"] = "identity"
        async with client.stream(
            "POST", url, headers=headers, json=body, follow_redirects=False
        ) as response:
            if response.status_code != 200:
                return Reply(response.status_code)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                return Reply("invalid_response")
            content = bytearray()
            async for chunk in response.aiter_bytes():
                if len(content) + len(chunk) > 2 * 1024 * 1024:
                    return Reply("invalid_response")
                content.extend(chunk)
    except httpx.TimeoutException:
        return Reply("timeout")
    except (httpx.NetworkError, httpx.RemoteProtocolError):
        return Reply("network")
    except httpx.HTTPError:
        return Reply("invalid_response")
    return parse(target, bytes(content))


async def route(
    profile: Profile,
    attempt: Callable[[Target], Awaitable[Reply]],
    *,
    allow_fallback: bool,
    clock=time.monotonic,
) -> tuple[int, dict]:
    deadline = clock() + profile.budget_s
    trace = []
    targets = profile.targets if allow_fallback else profile.targets[:1]
    for target in targets:
        remaining = deadline - clock()
        if remaining <= 0:
            return 504, {"error": "deadline", "attempts": trace}
        try:
            async with asyncio.timeout(min(target.timeout_s, remaining)):
                reply = await attempt(target)
        except TimeoutError:
            reply = Reply("timeout")
        outcome = reply.outcome
        trace.append({"target": target.name, "outcome": outcome})
        if outcome == 200:
            return 200, {"content": reply.text, "target": target.name, "attempts": trace}
        if outcome not in ("network", "timeout", 408, 429) and not (
            isinstance(outcome, int) and 500 <= outcome <= 599
        ):
            break
    status = 504 if outcome in ("timeout", 408, 504) else 502
    return status, {"error": "upstream_failure", "attempts": trace}
