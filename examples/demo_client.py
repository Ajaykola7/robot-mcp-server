#!/usr/bin/env python3
"""Drive the robot through MCP from a script, the way a model would.

    python3 examples/demo_client.py

It starts server.py as a child process, does the MCP handshake, and sorts the
red and blue blocks into their bins. One step deliberately takes the direct
route through the keep-out zone, to show the safety layer refusing it.
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from robot_mcp.client import StdioClient  # noqa: E402
from robot_mcp.render import render_scene  # noqa: E402

PLAN = [
    ("pick", {"object_id": "red_1"}),
    ("place_in_bin", {"bin": "red_bin"}),
    ("move_to", {"x": 0.75, "y": 0.10}),
    ("move_to", {"x": 0.50, "y": 0.10}),
    ("pick", {"object_id": "red_2"}),
    ("place_in_bin", {"bin": "red_bin"}),       # straight through the keep-out zone: refused
    ("move_to", {"x": 0.50, "y": 0.10}),        # so go round it
    ("place_in_bin", {"bin": "red_bin"}),
    ("move_to", {"x": 0.50, "y": 0.10}),
    ("pick", {"object_id": "blue_2"}),
    ("move_to", {"x": 0.75, "y": 0.10}),
    ("place_in_bin", {"bin": "blue_bin"}),
    ("move_to", {"x": 0.75, "y": 0.10}),
    ("move_to", {"x": 0.50, "y": 0.10}),
    ("pick", {"object_id": "blue_1"}),
    ("move_to", {"x": 0.50, "y": 0.10}),
    ("move_to", {"x": 0.75, "y": 0.10}),
    ("place_in_bin", {"bin": "blue_bin"}),
    ("move_to", {"x": 0.75, "y": 0.10}),        # step back so the bins are visible
]


def main() -> int:
    with StdioClient([sys.executable, os.path.join(ROOT, "server.py")]) as client:
        info = client.initialize()
        print("connected: %s %s, protocol %s" % (
            info["serverInfo"]["name"], info["serverInfo"]["version"], info["protocolVersion"]))
        print("tools: %s\n" % ", ".join(tool["name"] for tool in client.list_tools()))

        state, _ = client.call_tool("get_state")
        print("start\n%s\n" % render_scene(state))

        for name, arguments in PLAN:
            payload, is_error = client.call_tool(name, arguments)
            text = payload if is_error else payload["message"]
            print("%-13s %-28s -> %s" % (name, json.dumps(arguments), text))

        state, _ = client.call_tool("get_state")
        print("\nend\n%s\n" % render_scene(state))
        for bin_ in state["bins"]:
            print("%s: %s" % (bin_["name"], ", ".join(bin_["contents"])))
        stats = state["stats"]
        print("%d moves, %.2f m travelled, %d command refused by the safety layer" % (
            stats["moves"], stats["distance_m"], stats["refusals"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
