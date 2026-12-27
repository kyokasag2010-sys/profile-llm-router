import argparse
import asyncio
import json
import os
from pathlib import Path

import uvicorn

from .config import load
from .router import Reply, route
from .server import create_app


def outcome(value):
    if value in ("timeout", "network", "invalid_response"):
        return value
    if value.isdecimal() and 100 <= int(value) <= 599:
        return int(value)
    raise argparse.ArgumentTypeError(
        "expected an HTTP status, timeout, network or invalid_response"
    )


def main():
    parser = argparse.ArgumentParser(prog="profile-router")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser(
        "rehearse", help="simulate failures without sending HTTP requests"
    )
    demo.add_argument("config", type=Path)
    demo.add_argument("profile")
    demo.add_argument("outcomes", type=outcome, nargs="+")
    demo.add_argument("--allow-fallback", action="store_true")
    server = commands.add_parser("serve", help="serve on 127.0.0.1")
    server.add_argument("config", type=Path)
    server.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "serve":
        if not 1 <= args.port <= 65535:
            parser.error("invalid port")
        try:
            app = create_app(load(args.config, env=os.environ), os.getenv("ROUTER_TOKEN", ""))
        except (OSError, ValueError) as error:
            parser.error(str(error))
        uvicorn.run(
            app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False
        )
        return
    try:
        profiles = load(args.config)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.profile not in profiles:
        parser.error("unknown task profile")
    outcomes = iter(args.outcomes)

    elapsed = 0.0

    async def simulate(target):
        nonlocal elapsed
        try:
            value = next(outcomes)
            if value == "timeout":
                elapsed += target.timeout_s
            return Reply(value, "simulated")
        except StopIteration:
            parser.error(f"missing simulated outcome for {target.name}")

    status, result = asyncio.run(
        route(
            profiles[args.profile],
            simulate,
            allow_fallback=args.allow_fallback,
            clock=lambda: elapsed,
        )
    )
    print(json.dumps({"status": status, **result}, indent=2))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
