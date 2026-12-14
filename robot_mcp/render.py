"""Draw the scene returned by get_state as text, for demos and debugging."""
from __future__ import annotations

from typing import List


def render_scene(state: dict, columns: int = 50, rows: int = 15) -> str:
    """Top view of the table.

    R, B, G  blocks by colour     @  gripper     x  keep-out zone     :  bin
    Blocks inside a bin are written side by side in the middle of the bin.
    """
    workspace = state["workspace"]
    width = workspace["x_max"] - workspace["x_min"]
    height = workspace["y_max"] - workspace["y_min"]

    def cell(x: float, y: float):
        col = int((x - workspace["x_min"]) / width * columns)
        row = int((y - workspace["y_min"]) / height * rows)
        return min(max(row, 0), rows - 1), min(max(col, 0), columns - 1)

    grid: List[List[str]] = [["."] * columns for _ in range(rows)]

    def fill(rect: dict, mark: str) -> None:
        top, left = cell(rect["x_min"], rect["y_min"])
        bottom, right = cell(rect["x_max"], rect["y_max"])
        for r in range(top, bottom + 1):
            for c in range(left, right + 1):
                grid[r][c] = mark

    for zone in state["keep_out_zones"]:
        fill(zone, "x")
    for bin_ in state["bins"]:
        fill(bin_, ":")

    colors = {obj["id"]: obj["color"] for obj in state["objects"]}
    for bin_ in state["bins"]:
        r, c = cell(0.5 * (bin_["x_min"] + bin_["x_max"]), 0.5 * (bin_["y_min"] + bin_["y_max"]))
        start = c - len(bin_["contents"]) // 2
        for offset, object_id in enumerate(bin_["contents"]):
            grid[r][min(max(start + offset, 0), columns - 1)] = colors[object_id][0].upper()
    for obj in state["objects"]:
        if obj["status"].startswith("in_bin") or obj["status"] == "held":
            continue
        r, c = cell(obj["x"], obj["y"])
        grid[r][c] = obj["color"][0].upper()
    r, c = cell(state["gripper"]["x"], state["gripper"]["y"])
    grid[r][c] = "@"

    border = "+" + "-" * columns + "+"
    return "\n".join([border] + ["|" + "".join(line) + "|" for line in grid] + [border])
