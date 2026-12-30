#!/usr/bin/env python3
"""The figure at the top of the README: the demo session, drawn from above.

    python3 scripts/figure.py        (needs matplotlib)

It runs the same scripted session as examples/demo_client.py, over MCP against server.py
started as a child process, and draws where the gripper went and the command the safety
layer refused.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from robot_mcp.client import StdioClient  # noqa: E402

COLOURS = {"red": "#d93025", "blue": "#1a73e8", "green": "#188038"}
REFUSED_PATH = re.compile(r"from \(([-\d.]+), ([-\d.]+)\) to \(([-\d.]+), ([-\d.]+)\)")


def demo_plan():
    spec = importlib.util.spec_from_file_location("demo_client", os.path.join(ROOT, "examples", "demo_client.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PLAN


def run_session():
    """Returns the scene before and after, the gripper's stops with what it held, and the refused paths."""
    with StdioClient([sys.executable, os.path.join(ROOT, "server.py")]) as client:
        client.initialize()
        before, _ = client.call_tool("get_state")
        stops = [((before["gripper"]["x"], before["gripper"]["y"]), None)]
        refused = []
        for name, arguments in demo_plan():
            payload, is_error = client.call_tool(name, arguments)
            if is_error:
                match = REFUSED_PATH.search(payload)
                if match:
                    ax, ay, bx, by = map(float, match.groups())
                    refused.append(((ax, ay), (bx, by), name, arguments))
                continue
            gripper = payload["gripper"]
            stops.append(((gripper["x"], gripper["y"]), gripper["holding"]))
        after, _ = client.call_tool("get_state")
    return before, after, stops, refused


def entry_point(a, b, zone, samples=2000):
    """The first point of the straight path a-b inside the zone."""
    for i in range(samples + 1):
        t = i / samples
        x, y = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        if zone["x_min"] <= x <= zone["x_max"] and zone["y_min"] <= y <= zone["y_max"]:
            return x, y
    return b


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join(ROOT, "docs", "session.png"))
    arguments = parser.parse_args()
    before, after, stops, refused = run_session()
    colour_of = {o["id"]: o["color"] for o in before["objects"]}

    figure, axis = plt.subplots(figsize=(12, 7.6))
    w = before["workspace"]
    axis.add_patch(Rectangle((w["x_min"], w["y_min"]), w["x_max"] - w["x_min"], w["y_max"] - w["y_min"],
                             facecolor="#f8f9fa", edgecolor="#9aa0a6", lw=1.2, zorder=0))
    for zone in before["keep_out_zones"]:
        axis.add_patch(Rectangle((zone["x_min"], zone["y_min"]), zone["x_max"] - zone["x_min"], zone["y_max"] - zone["y_min"],
                                 facecolor="#fce8e6", edgecolor="#d93025", hatch="///", lw=1.2, zorder=1))
        axis.text(0.5 * (zone["x_min"] + zone["x_max"]), zone["y_max"] - 0.03, "keep-out zone\na person works here",
                  ha="center", va="bottom", fontsize=10, color="#a50e0e", fontweight="bold", zorder=6,
                  bbox=dict(facecolor="white", edgecolor="none", alpha=0.85, pad=2))
    for bin_ in after["bins"]:
        colour = COLOURS[bin_["name"].split("_")[0]]
        axis.add_patch(Rectangle((bin_["x_min"], bin_["y_min"]), bin_["x_max"] - bin_["x_min"], bin_["y_max"] - bin_["y_min"],
                                 facecolor=colour, alpha=0.12, edgecolor=colour, lw=2, zorder=1))
        axis.text(0.5 * (bin_["x_min"] + bin_["x_max"]), bin_["y_max"] + 0.012,
                  "%s: %s" % (bin_["name"], ", ".join(bin_["contents"])), ha="center", va="top", fontsize=9.5, color=colour)

    # The gripper's path, one segment per command, coloured by the block it carried on the way (grey when empty).
    for (a, held), (b, _) in zip(stops, stops[1:]):
        colour = COLOURS[colour_of[held]] if held else "#9aa0a6"
        axis.annotate("", xy=b, xytext=a, zorder=3,
                      arrowprops=dict(arrowstyle="-|>", color=colour, lw=2.6 if held else 1.6, shrinkA=2, shrinkB=2))

    for obj in before["objects"]:
        axis.add_patch(Rectangle((obj["x"] - 0.018, obj["y"] - 0.018), 0.036, 0.036, color=COLOURS[obj["color"]], zorder=4))
        axis.text(obj["x"], obj["y"] - 0.026, obj["id"], ha="center", va="bottom", fontsize=9, zorder=5)
    start = stops[0][0]
    axis.plot(*start, "o", ms=12, mfc="white", mec="#202124", mew=2, zorder=5)
    axis.text(start[0] + 0.018, start[1], "gripper starts here", va="center", fontsize=9.5, zorder=5)

    zone = before["keep_out_zones"][0]
    for a, b, name, args in refused:
        hit = entry_point(a, b, zone)
        axis.plot([a[0], b[0]], [a[1], b[1]], ls=(0, (4, 3)), color="#d93025", lw=1.6, zorder=3)
        axis.plot(*hit, marker="X", ms=16, color="#d93025", mec="white", mew=1.5, zorder=7)
        axis.text(0.5 * (zone["x_min"] + zone["x_max"]), hit[1] - 0.04, "refused: %s\nstraight through\nthe zone" % name,
                  ha="center", va="bottom", fontsize=9.5, color="#a50e0e", fontweight="bold", zorder=7,
                  bbox=dict(facecolor="white", edgecolor="none", alpha=0.9, pad=2))
    waypoints = sorted({p for (p, _) in stops[1:] if p[1] <= 0.101 and 0.45 <= p[0] <= 0.8})
    for p in waypoints:
        axis.text(p[0], p[1] - 0.012, "waypoint", ha="center", va="bottom", fontsize=8.5, color="#5f6368", zorder=5)

    s = after["stats"]
    axis.set_title("A scripted MCP client sorts the red and blue blocks: %d moves, %.2f m travelled, %d command refused by the safety layer"
                   % (s["moves"], s["distance_m"], s["refusals"]), fontsize=11.5, loc="left")
    axis.set_xlim(w["x_min"] - 0.02, w["x_max"] + 0.02)
    axis.set_ylim(w["y_max"] + 0.02, w["y_min"] - 0.03)
    axis.set_aspect("equal")
    axis.set_xlabel("x (m)")
    axis.set_ylabel("y (m)")
    for spine in axis.spines.values():
        spine.set_visible(False)
    figure.text(0.01, 0.01, "Blocks where they started. Arrows: the gripper's moves, thick and coloured while it carries a block. "
                "Dashed: the command the server refused.", fontsize=9, color="#5f6368")
    figure.tight_layout(rect=(0, 0.03, 1, 1))
    os.makedirs(os.path.dirname(arguments.out), exist_ok=True)
    figure.savefig(arguments.out, dpi=120, metadata={"Software": None})
    print("wrote %s" % arguments.out)


if __name__ == "__main__":
    main()
