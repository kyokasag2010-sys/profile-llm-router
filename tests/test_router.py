import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from profile_router.config import load
from profile_router.router import Reply, route
from profile_router.server import create_app

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "routes.toml"
KEYS = {"PRIMARY_API_KEY": "test-primary", "BACKUP_API_KEY": "test-backup"}
TOKEN = "test-" * 6
CHAT = {"choices": [{"message": {"content": "first"}}]}
GEMINI = {
    "candidates": [
        {
            "content": {
                "parts": [{"text": "hidden", "thought": True}, {"text": "se"}, {"text": "cond"}]
            }
        }
    ]
}


class ConfigTests(unittest.TestCase):
    def test_read_offline(self):
        self.assertEqual(load(EXAMPLE)["summary"].budget_s, 10)

    def test_missing_keys(self):
        with self.assertRaisesRegex(ValueError, "PRIMARY_API_KEY"):
            load(EXAMPLE, env={})

    def test_keys_not_in_repr(self):
        self.assertNotIn(KEYS["PRIMARY_API_KEY"], repr(load(EXAMPLE, env=KEYS)))

    def test_reject_bad_config(self):
        text = EXAMPLE.read_text()
        for old, new in [
            ("https://", "http://"),
            ("https://", "https://user:password@"),
            ("primary.example.com", "primary.example.com?key=value"),
            ('"fast", "backup"', '"fast","fast"'),
            ('"fast", "backup"', '"missing"'),
            ('["fast"]', "[]"),
            ("= 10", "= nan"),
            ("= 10", "= true"),
            ("= 10", "= 0"),
            ("timeout_s", "timeout"),
            ("fast-model", "../model"),
            ("PRIMARY_API_KEY", "ROUTER_TOKEN"),
            ("chat", "invalid"),
        ]:
            with self.subTest(new=new), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "bad.toml"
                path.write_text(text.replace(old, new))
                with self.assertRaises(ValueError):
                    load(path)


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_failures(self):
        profile = load(EXAMPLE)["summary"]
        for outcome in ("network", "timeout", 408, 429, 500, 503, 599):
            with self.subTest(outcome=outcome):
                attempt = AsyncMock(side_effect=[Reply(outcome), Reply(200, "ok")])
                status, result = await route(profile, attempt, allow_fallback=True)
                self.assertEqual((status, result["target"]), (200, "backup"))

    async def test_deadline_stops_next_attempt(self):
        attempt = AsyncMock(return_value=Reply(503))
        status, result = await route(
            load(EXAMPLE)["summary"],
            attempt,
            allow_fallback=True,
            clock=iter([0, 1, 11]).__next__,
        )
        self.assertEqual((status, result["error"]), (504, "deadline"))
        attempt.assert_awaited_once()

    async def test_timeout_cancels_primary(self):
        profile = load(EXAMPLE)["summary"]
        primary, backup = profile.targets
        profile = replace(profile, targets=(replace(primary, timeout_s=0.01), backup))

        async def blocked(target):
            if target == backup:
                return Reply(200, "ready")
            await asyncio.Event().wait()

        status, result = await route(profile, blocked, allow_fallback=True)
        self.assertEqual((status, result["attempts"][0]["outcome"]), (200, "timeout"))


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.responses = []

        def upstream(request):
            self.calls.append(request)
            result = self.responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        app = create_app(
            load(EXAMPLE, env=KEYS), TOKEN, transport=httpx.MockTransport(upstream)
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + TOKEN},
        )
        self.addAsyncCleanup(self.client.aclose)
        self.payload = {
            "task_profile_id": "summary",
            "message": "private message",
            "system_prompt": "be brief",
        }

    async def post(self, **overrides):
        return await self.client.post("/chat", json={**self.payload, **overrides})

    async def test_primary(self):
        self.responses = [httpx.Response(200, json=CHAT)]
        response = await self.post()
        self.assertEqual(response.json()["content"], "first")
        self.assertEqual(self.calls[0].url.path, "/v1/chat/completions")
        self.assertEqual(
            json.loads(self.calls[0].content)["messages"][0],
            {"role": "system", "content": "be brief"},
        )

    async def test_no_implicit_replay(self):
        self.responses = [httpx.Response(429)]
        response = await self.post()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(self.calls), 1)

    async def test_single_target(self):
        self.responses = [httpx.Response(503)]
        response = await self.post(task_profile_id="internal", use_fallback=True)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(self.calls), 1)

    async def test_provider_isolation(self):
        self.responses = [
            httpx.Response(429, headers={"Set-Cookie": "x=test"}),
            httpx.Response(200, json=GEMINI),
        ]
        response = await self.post(use_fallback=True)
        self.assertEqual(response.json()["content"], "second")
        primary, backup = self.calls
        self.assertEqual(primary.headers["authorization"], "Bearer test-primary")
        self.assertNotIn("authorization", backup.headers)
        self.assertNotIn("cookie", backup.headers)
        self.assertEqual(backup.headers["x-goog-api-key"], "test-backup")
        self.assertEqual(backup.url.path, "/v1beta/models/your-gemini-model:generateContent")
        self.assertEqual(
            json.loads(backup.content)["systemInstruction"]["parts"], [{"text": "be brief"}]
        )

    async def test_redirects_and_client_errors_stop(self):
        for status in (302, 400, 401, 403, 404, 422):
            self.responses = [
                httpx.Response(
                    status,
                    headers={"Location": "https://example.org/"},
                    text="internal details",
                )
            ]
            response = await self.post(use_fallback=True)
            self.assertEqual(response.status_code, 502)
            self.assertNotIn("internal details", response.text)
            self.assertEqual(len(response.json()["attempts"]), 1)

    async def test_invalid_reply_stops(self):
        for data in (b"not JSON", b"{}", b'{"choices":[{"message":{"content":null}}]}'):
            self.responses = [httpx.Response(200, content=data)]
            response = await self.post(use_fallback=True)
            self.assertEqual(response.json()["attempts"][0]["outcome"], "invalid_response")

    async def test_large_reply_stops(self):
        self.responses = [
            httpx.Response(200, content=b" " * (2 * 1024 * 1024) + json.dumps(CHAT).encode())
        ]
        response = await self.post(use_fallback=True)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.json()["attempts"], [{"target": "fast", "outcome": "invalid_response"}]
        )

    async def test_bad_client_token_at_startup(self):
        for token in ("", "short", " " * 32, "a" * 32 + "\n"):
            with self.assertRaises(ValueError):
                create_app(load(EXAMPLE, env=KEYS), token)

    async def test_transport_failures_redacted(self):
        self.responses = [
            httpx.ConnectError("test-primary"),
            httpx.ReadTimeout("private message"),
        ]
        response = await self.post(use_fallback=True)
        self.assertEqual(response.status_code, 504)
        self.assertNotIn("private", response.text)
        self.assertNotIn("test-primary", response.text)

    async def test_access(self):
        self.client.headers.clear()
        self.assertEqual((await self.client.get("/health")).json(), {"status": "ok"})
        self.assertEqual((await self.post()).status_code, 401)
        self.assertFalse(self.calls)

    async def test_bad_input(self):
        for values in (
            {"message": ""},
            {"task_profile_id": "other"},
            {"use_fallback": "true"},
            {"model": "other"},
            {"base_url": "https://example.org"},
        ):
            self.assertEqual((await self.post(**values)).status_code, 400)
        self.assertEqual((await self.client.post("/chat", content=b"{")).status_code, 400)
        self.assertEqual((await self.post(message="x" * 65537)).status_code, 413)
        self.assertFalse(self.calls)
