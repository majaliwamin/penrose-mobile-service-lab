"""CLI for the independent Penrose Identity Service."""
import argparse
import os
import sys

from app.identity_service.server import build_identity_server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("PENROSE_IDENTITY_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PENROSE_IDENTITY_PORT", "8767")))
    args = parser.parse_args(argv)
    token = os.environ.get("PENROSE_IDENTITY_SERVICE_TOKEN", "")
    if len(token) < 32:
        print("PENROSE_IDENTITY_SERVICE_TOKEN must contain at least 32 random characters.", file=sys.stderr)
        return 2
    try:
        server = build_identity_server(args.host, args.port, service_token=token)
    except ValueError as exc:
        print(f"Identity Service startup rejected: {exc}", file=sys.stderr)
        return 2
    host, port = server.server_address[:2]
    print(f"Penrose Identity Service listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())