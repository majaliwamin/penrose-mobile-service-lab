"""Command-line entry point for the local workstation Device Agent."""

from __future__ import annotations

import argparse
import os
import secrets
import sys

from app.device_agent.server import build_device_agent_server

TOKEN_ENV = "PENROSE_DEVICE_AGENT_TOKEN"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get(
        "PENROSE_DEVICE_AGENT_HOST", "127.0.0.1"
    ))
    parser.add_argument("--port", type=int, default=int(
        os.environ.get("PENROSE_DEVICE_AGENT_PORT", "8766")
    ))
    args = parser.parse_args(argv)

    token = os.environ.get(TOKEN_ENV, "")
    if len(token) < 32:
        print(
            f"{TOKEN_ENV} must be configured with at least 32 random characters.",
            file=sys.stderr,
        )
        return 2

    try:
        server = build_device_agent_server(
            args.host, args.port, token=token
        )
    except ValueError as exc:
        print(f"Device Agent startup rejected: {exc}", file=sys.stderr)
        return 2

    host, port = server.server_address[:2]
    print(f"Penrose Device Agent listening on http://{host}:{port}")
    print(f"Bearer token configured ({len(token)} characters); value not displayed.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
