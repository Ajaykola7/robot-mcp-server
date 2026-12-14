"""A simulated pick-and-place cell: a gripper over a table with blocks, bins
and a keep-out zone, plus the safety layer that every command passes through.

The model never moves the robot directly. It asks for a skill (pick, place,
stack, move), and the request is carried out only if it passes these checks:

  * the emergency stop is not engaged
  * the target is inside the workspace
  * the target is not inside a keep-out zone
  * the straight path to the target does not cross a keep-out zone

All positions are in metres on the table plane. The gripper travels at a
fixed height above everything on the table, so only its x and y matter.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

BLOCK_SIZE = 0.04           # blocks are cubes
MIN_SPACING = 0.06          # closest two block centres may be on the table
EDGE_MARGIN = 0.02          # closest a block centre may be to the table edge
MAX_STACK = 3               # blocks in one stack


class SafetyError(Exception):
    """The safety layer refused the command. Nothing moved."""


class TaskError(Exception):
    """The command was safe but cannot be done in the current state."""


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    @property
    def center(self) -> Tuple[float, float]:
        return (0.5 * (self.x0 + self.x1), 0.5 * (self.y0 + self.y1))

    def crossed_by(self, ax: float, ay: float, bx: float, by: float) -> bool:
        """Does the segment a-b touch this rectangle? (slab method)"""
        t_enter, t_exit = 0.0, 1.0
        for origin, delta, lo, hi in ((ax, bx - ax, self.x0, self.x1), (ay, by - ay, self.y0, self.y1)):
            if abs(delta) < 1e-12:
                if origin < lo or origin > hi:
                    return False
            else:
                t0, t1 = (lo - origin) / delta, (hi - origin) / delta
                if t0 > t1:
                    t0, t1 = t1, t0
                t_enter, t_exit = max(t_enter, t0), min(t_exit, t1)
                if t_enter > t_exit:
                    return False
        return True

    def describe(self) -> dict:
        return {"x_min": self.x0, "x_max": self.x1, "y_min": self.y0, "y_max": self.y1}


@dataclass
class Block:
    id: str
    color: str
    x: float
    y: float
    on: Optional[str] = None        # id of the block underneath, if stacked
    in_bin: Optional[str] = None
    held: bool = False


@dataclass
class Bin:
    name: str
    rect: Rect
    capacity: int = 4
    contents: List[str] = field(default_factory=list)


class World:
    def __init__(self) -> None:
        self.workspace = Rect(0.0, 0.0, 1.0, 0.6)
        self.keep_out: Dict[str, Rect] = {"operator_zone": Rect(0.55, 0.20, 0.70, 0.60)}
        self.bins: Dict[str, Bin] = {
            "red_bin": Bin("red_bin", Rect(0.78, 0.05, 0.94, 0.21)),
            "blue_bin": Bin("blue_bin", Rect(0.78, 0.39, 0.94, 0.55)),
        }
        self.blocks: Dict[str, Block] = {
            b.id: b for b in (
                Block("red_1", "red", 0.20, 0.15),
                Block("red_2", "red", 0.35, 0.45),
                Block("blue_1", "blue", 0.25, 0.40),
                Block("blue_2", "blue", 0.45, 0.20),
                Block("green_1", "green", 0.15, 0.30),
            )
        }
        self.gripper = (0.10, 0.05)
        self.holding: Optional[str] = None
        self.estop_engaged = False
        self.estop_reason: Optional[str] = None
        self.moves = 0
        self.refusals = 0
        self.distance = 0.0

    # ---- reading the scene ---------------------------------------------
    def _block(self, object_id: str) -> Block:
        block = self.blocks.get(object_id)
        if block is None:
            raise TaskError("Unknown object '%s'. Known objects: %s." % (object_id, ", ".join(sorted(self.blocks))))
        return block

    def _block_above(self, object_id: str) -> Optional[str]:
        for block in self.blocks.values():
            if block.on == object_id:
                return block.id
        return None

    def _stack_height(self, object_id: str) -> int:
        """How many blocks are in the stack up to and including this one."""
        height, current = 1, self.blocks[object_id]
        while current.on is not None:
            height += 1
            current = self.blocks[current.on]
        return height

    def _status(self, block: Block) -> str:
        if block.held:
            return "held"
        if block.in_bin:
            return "in_bin:%s" % block.in_bin
        if block.on:
            return "stacked_on:%s" % block.on
        return "on_table"

    def state(self) -> dict:
        return {
            "workspace": self.workspace.describe(),
            "gripper": {"x": round(self.gripper[0], 4), "y": round(self.gripper[1], 4), "holding": self.holding},
            "emergency_stop": {"engaged": self.estop_engaged, "reason": self.estop_reason},
            "objects": [
                {
                    "id": b.id,
                    "color": b.color,
                    "x": round(b.x, 4),
                    "y": round(b.y, 4),
                    "status": self._status(b),
                    "clear_on_top": self._block_above(b.id) is None,
                }
                for b in self.blocks.values()
            ],
            "bins": [
                dict(name=b.name, capacity=b.capacity, contents=list(b.contents), **b.rect.describe())
                for b in self.bins.values()
            ],
            "keep_out_zones": [dict(name=name, **rect.describe()) for name, rect in self.keep_out.items()],
            "stats": {"moves": self.moves, "refusals": self.refusals, "distance_m": round(self.distance, 4)},
        }

    def sorted_by_color(self) -> bool:
        """True when every red block is in red_bin and every blue block in blue_bin."""
        return all(
            block.in_bin == "%s_bin" % block.color
            for block in self.blocks.values() if "%s_bin" % block.color in self.bins
        )

    # ---- the safety layer ----------------------------------------------
    def _require_running(self) -> None:
        if self.estop_engaged:
            raise SafetyError(
                "Emergency stop is engaged (%s). Nothing will move until a person confirms it is safe and "
                "reset_emergency_stop is called with confirm=true." % (self.estop_reason or "no reason given"))

    def _check_motion(self, x: float, y: float) -> None:
        """Raise SafetyError unless the gripper may travel straight to (x, y)."""
        self._require_running()
        if not self.workspace.contains(x, y):
            w = self.workspace
            raise SafetyError("Target (%.3f, %.3f) is outside the workspace: x %.2f to %.2f, y %.2f to %.2f."
                              % (x, y, w.x0, w.x1, w.y0, w.y1))
        gx, gy = self.gripper
        for name, zone in self.keep_out.items():
            where = "x %.2f to %.2f, y %.2f to %.2f" % (zone.x0, zone.x1, zone.y0, zone.y1)
            if zone.contains(x, y):
                raise SafetyError("Target (%.3f, %.3f) is inside keep-out zone '%s' (%s)." % (x, y, name, where))
            if zone.crossed_by(gx, gy, x, y):
                raise SafetyError(
                    "The straight path from (%.3f, %.3f) to (%.3f, %.3f) crosses keep-out zone '%s' (%s). "
                    "Go around it: use move_to to reach a waypoint outside the zone first."
                    % (gx, gy, x, y, name, where))

    def _travel(self, x: float, y: float) -> None:
        self.distance += math.hypot(x - self.gripper[0], y - self.gripper[1])
        self.gripper = (x, y)
        self.moves += 1

    # ---- skills ---------------------------------------------------------
    def move_to(self, x: float, y: float) -> str:
        self._check_motion(x, y)
        self._travel(x, y)
        if self.holding:
            held = self.blocks[self.holding]
            held.x, held.y = x, y
        return "Gripper is at (%.3f, %.3f)." % (x, y)

    def pick(self, object_id: str) -> str:
        self._require_running()
        block = self._block(object_id)
        if self.holding:
            raise TaskError("Already holding %s. Put it down before picking something else." % self.holding)
        if block.in_bin:
            raise TaskError("%s is already in %s. Picking out of a bin is not supported." % (block.id, block.in_bin))
        above = self._block_above(block.id)
        if above:
            raise TaskError("%s has %s on top of it. Move %s first." % (block.id, above, above))
        self._check_motion(block.x, block.y)
        self._travel(block.x, block.y)
        block.on = None
        block.held = True
        self.holding = block.id
        return "Picked up %s." % block.id

    def _held(self) -> Block:
        if not self.holding:
            raise TaskError("The gripper is empty. Pick something up first.")
        return self.blocks[self.holding]

    def _release(self, block: Block, x: float, y: float) -> None:
        self._travel(x, y)
        block.x, block.y = x, y
        block.held = False
        self.holding = None

    def place(self, x: float, y: float) -> str:
        self._require_running()
        block = self._held()
        w = self.workspace
        if not (w.x0 + EDGE_MARGIN <= x <= w.x1 - EDGE_MARGIN and w.y0 + EDGE_MARGIN <= y <= w.y1 - EDGE_MARGIN):
            raise SafetyError("(%.3f, %.3f) is too close to the table edge or off the table. Stay %.2f m inside "
                              "x %.2f to %.2f, y %.2f to %.2f." % (x, y, EDGE_MARGIN, w.x0, w.x1, w.y0, w.y1))
        self._check_motion(x, y)
        for bin_ in self.bins.values():
            if bin_.rect.contains(x, y):
                raise TaskError("(%.3f, %.3f) is inside %s. Use place_in_bin for that." % (x, y, bin_.name))
        for other in self.blocks.values():
            if other.id == block.id or other.in_bin or other.held:
                continue
            if math.hypot(other.x - x, other.y - y) < MIN_SPACING:
                raise TaskError("(%.3f, %.3f) is too close to %s at (%.3f, %.3f). Keep %.2f m between blocks, "
                                "or use stack_on." % (x, y, other.id, other.x, other.y, MIN_SPACING))
        self._release(block, x, y)
        return "Placed %s on the table at (%.3f, %.3f)." % (block.id, x, y)

    def place_in_bin(self, bin_name: str) -> str:
        self._require_running()
        block = self._held()
        bin_ = self.bins.get(bin_name)
        if bin_ is None:
            raise TaskError("Unknown bin '%s'. Known bins: %s." % (bin_name, ", ".join(sorted(self.bins))))
        if len(bin_.contents) >= bin_.capacity:
            raise TaskError("%s is full (%d of %d)." % (bin_.name, len(bin_.contents), bin_.capacity))
        x, y = bin_.rect.center
        self._check_motion(x, y)
        self._release(block, x, y)
        block.in_bin = bin_.name
        bin_.contents.append(block.id)
        return "Dropped %s into %s (%d of %d)." % (block.id, bin_.name, len(bin_.contents), bin_.capacity)

    def stack_on(self, object_id: str) -> str:
        self._require_running()
        block = self._held()
        target = self._block(object_id)
        if target.id == block.id:
            raise TaskError("Cannot stack %s on itself." % block.id)
        if target.in_bin:
            raise TaskError("%s is in %s. Stacking inside a bin is not supported." % (target.id, target.in_bin))
        above = self._block_above(target.id)
        if above:
            raise TaskError("%s already has %s on top of it. Stack on %s instead." % (target.id, above, above))
        if self._stack_height(target.id) >= MAX_STACK:
            raise SafetyError("That stack is already %d blocks high, the limit." % MAX_STACK)
        self._check_motion(target.x, target.y)
        self._release(block, target.x, target.y)
        block.on = target.id
        return "Stacked %s on %s." % (block.id, target.id)

    # ---- emergency stop -------------------------------------------------
    def emergency_stop(self, reason: Optional[str] = None) -> str:
        self.estop_engaged = True
        self.estop_reason = reason or "no reason given"
        return "Emergency stop engaged. The robot will not move until it is reset."

    def reset_emergency_stop(self, confirm: bool) -> str:
        if not self.estop_engaged:
            return "The emergency stop was not engaged."
        if confirm is not True:
            raise SafetyError("Reset refused: confirm must be true. Only reset after a person has checked the cell.")
        self.estop_engaged = False
        self.estop_reason = None
        return "Emergency stop cleared. The robot can move again."
