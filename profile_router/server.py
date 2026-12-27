"""Loopback service. Clients may only select configured profiles."""

import json
from secrets import compare_digest

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .config import Profile
from .router import route, send

MAX_BYTES = 65536


def create_app(profiles: dict[str, Profile], token: str, *, transport=None):
    if not token.isascii() or not token.isprintable() or " " in token or len(token) < 24:
        raise ValueError("set ROUTER_TOKEN to at least 24 visible ASCII characters")
    expected = "Bearer " + token

    async def health(request):
        return JSONResponse({"status": "ok"})

    async def chat(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.isascii() or not compare_digest(auth, expected):
            return JSONResponse({"error": "unauthorized"}, 401)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BYTES:
                return JSONResponse({"error": "body_too_large"}, 413)
            body.extend(chunk)
        try:
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict) or payload.keys() - {
                "message",
                "system_prompt",
                "task_profile_id",
                "use_fallback",
            }:
                raise ValueError
            name = payload["task_profile_id"]
            message = payload["message"]
            system = payload.get("system_prompt", "")
            fallback = payload.get("use_fallback", False)
            if not (
                isinstance(name, str)
                and name in profiles
                and isinstance(message, str)
                and message.strip()
                and isinstance(system, str)
                and isinstance(fallback, bool)
            ):
                raise ValueError
            (message + system).encode("utf-8")
        except (ValueError, KeyError, RecursionError):
            return JSONResponse({"error": "invalid_request"}, 400)

        async def attempt(target):
            # Keep cookies scoped to one attempt. Never read proxy variables.
            async with httpx.AsyncClient(
                transport=transport, trust_env=False, timeout=None
            ) as client:
                return await send(client, target, message, system)

        status, result = await route(profiles[name], attempt, allow_fallback=fallback)
        return JSONResponse(result, status, headers={"Cache-Control": "no-store"})

    return Starlette(routes=[Route("/health", health), Route("/chat", chat, methods=["POST"])])
