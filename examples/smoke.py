"""Run a local HTTP round trip using fake keys and two simulated model endpoints."""

import json
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import uvicorn

from profile_router.config import load
from profile_router.server import create_app


class FakeModels(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/chat/completions" and data["messages"][-1]["content"] == "hello":
            self.send_error(429)
        elif (
            self.path == "/v1beta/models/your-gemini-model:generateContent"
            and data["contents"][0]["parts"][0]["text"] == "hello"
        ):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"candidates":[{"content":{"parts":[{"text":"hello back"}]}}]}')
        else:
            self.send_error(400)


def main():
    token = "offline-smoke-test-token"
    with (
        HTTPServer(("127.0.0.1", 0), FakeModels) as models,
        tempfile.TemporaryDirectory() as tmp,
        socket.socket() as sock,
    ):
        url = f"http://127.0.0.1:{models.server_port}"
        example = Path(__file__).with_name("routes.toml").read_text()
        config = Path(tmp) / "local.toml"
        config.write_text(
            example.replace("https://primary.example.com", url).replace(
                "https://generativelanguage.googleapis.com", url
            )
        )
        profiles = load(config, env={"PRIMARY_API_KEY": "fake", "BACKUP_API_KEY": "fake"})
        app = create_app(profiles, token)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        threading.Thread(target=models.serve_forever, daemon=True).start()
        worker.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.01)
            else:
                raise RuntimeError("router failed to start")
            with httpx.Client(trust_env=False) as client:
                response = client.post(
                    f"http://127.0.0.1:{sock.getsockname()[1]}/chat",
                    headers={"Authorization": "Bearer " + token},
                    json={
                        "task_profile_id": "summary",
                        "message": "hello",
                        "use_fallback": True,
                    },
                )
                response.raise_for_status()
                result = response.json()
                if result["content"] != "hello back" or [
                    item["outcome"] for item in result["attempts"]
                ] != [429, 200]:
                    raise RuntimeError(result)
                print(json.dumps(result, indent=2))
        finally:
            server.should_exit = True
            worker.join(timeout=3)
            models.shutdown()


if __name__ == "__main__":
    main()
