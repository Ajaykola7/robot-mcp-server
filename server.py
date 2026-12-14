#!/usr/bin/env python3
"""Run the robot MCP server on stdin and stdout.

    python3 server.py [--audit-log FILE]

Point an MCP client at this command. Protocol messages go to stdout, one JSON
object per line; anything meant for a person goes to stderr.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from robot_mcp import SERVER_NAME, SERVER_VERSION, build_server  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="MCP server for a simulated pick-and-place robot.")
    parser.add_argument("--audit-log", metavar="FILE", help="append every tool call to this file as JSON lines")
    args = parser.parse_args()

    server = build_server(audit_path=args.audit_log)
    print("%s %s listening on stdio" % (SERVER_NAME, SERVER_VERSION), file=sys.stderr)
    try:
        server.serve(sys.stdin, sys.stdout)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
