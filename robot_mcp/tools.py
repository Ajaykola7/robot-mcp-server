"""The robot cell exposed as MCP tools and resources."""
from __future__ import annotations

import json
from typing import Callable, Optional

from .protocol import McpServer, Resource, Tool, ToolError
from .world import SafetyError, TaskError, World

SERVER_NAME = "robot-mcp-server"
SERVER_VERSION = "1.0.0"

INSTRUCTIONS = (
    "You control a simulated pick-and-place robot over a table. Call get_state first: it lists the blocks, "
    "the bins, the keep-out zones and where the gripper is. Positions are in metres. The gripper moves in "
    "straight lines; a move whose straight path crosses a keep-out zone is refused, so route around the zone "
    "with move_to waypoints. A refused command changes nothing: read the reason and try a different approach. "
    "If anything looks unsafe, call emergency_stop."
)

_NO_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": False}
_XY = {
    "type": "object",
    "properties": {
        "x": {"type": "number", "description": "metres along the table, 0 to 1.0"},
        "y": {"type": "number", "description": "metres across the table, 0 to 0.6"},
    },
    "required": ["x", "y"],
    "additionalProperties": False,
}


def _object_schema(description: str) -> dict:
    return {
        "type": "object",
        "properties": {"object_id": {"type": "string", "minLength": 1, "description": description}},
        "required": ["object_id"],
        "additionalProperties": False,
    }


def build_server(world: Optional[World] = None, audit_path: Optional[str] = None) -> McpServer:
    """An MCP server wired to a robot cell. Every tool call is written to the
    audit log, and to `audit_path` as JSON lines when one is given."""
    world = world or World()
    server = McpServer(SERVER_NAME, SERVER_VERSION, instructions=INSTRUCTIONS)
    audit = []

    def record(tool: str, arguments: dict, ok: bool, detail: str) -> None:
        entry = {"seq": len(audit) + 1, "tool": tool, "arguments": arguments, "ok": ok, "detail": detail}
        audit.append(entry)
        if audit_path:
            with open(audit_path, "a") as f:
                f.write(json.dumps(entry) + "\n")

    def skill(name: str, action: Callable[[dict], str]) -> Callable[[dict], dict]:
        """Run a robot skill, log it, and turn refusals into tool errors."""
        def handler(arguments: dict) -> dict:
            try:
                message = action(arguments)
            except SafetyError as error:
                world.refusals += 1
                record(name, arguments, False, "refused: %s" % error)
                raise ToolError("REFUSED by the safety layer. %s" % error)
            except TaskError as error:
                record(name, arguments, False, "not possible: %s" % error)
                raise ToolError("Not possible. %s" % error)
            record(name, arguments, True, message)
            state = world.state()
            return {"ok": True, "message": message, "gripper": state["gripper"],
                    "emergency_stop": state["emergency_stop"]["engaged"]}
        return handler

    def get_state(arguments: dict) -> dict:
        record("get_state", arguments, True, "state read")
        return world.state()

    server.add_tool(Tool(
        "get_state",
        "Read the whole scene: gripper position and what it holds, every block with its position and status, "
        "the bins and their contents, the keep-out zones, and whether the emergency stop is engaged. "
        "Changes nothing.",
        _NO_ARGUMENTS, get_state, title="Read the scene", read_only=True))
    server.add_tool(Tool(
        "move_to",
        "Move the gripper in a straight line to (x, y), carrying whatever it holds. Use it for waypoints that "
        "take the gripper around a keep-out zone. Refused if the target is outside the workspace, inside a "
        "keep-out zone, or the straight path crosses one.",
        _XY, skill("move_to", lambda a: world.move_to(float(a["x"]), float(a["y"]))), title="Move the gripper"))
    server.add_tool(Tool(
        "pick",
        "Move to a block and pick it up. The gripper must be empty and nothing may be on top of the block. "
        "Refused if the path to it crosses a keep-out zone.",
        _object_schema("id of the block to pick up, for example red_1"),
        skill("pick", lambda a: world.pick(a["object_id"])), title="Pick up a block"))
    server.add_tool(Tool(
        "place",
        "Put the held block down on the table at (x, y). The spot must be at least 0.06 m from other blocks "
        "and outside the bins and keep-out zones.",
        _XY, skill("place", lambda a: world.place(float(a["x"]), float(a["y"]))), title="Place on the table"))
    server.add_tool(Tool(
        "place_in_bin",
        "Drop the held block into a bin. The gripper travels in a straight line to the centre of the bin.",
        {
            "type": "object",
            "properties": {"bin": {"type": "string", "minLength": 1, "description": "name of the bin, for example red_bin"}},
            "required": ["bin"],
            "additionalProperties": False,
        },
        skill("place_in_bin", lambda a: world.place_in_bin(a["bin"])), title="Drop into a bin"))
    server.add_tool(Tool(
        "stack_on",
        "Put the held block on top of another block. Stacks may be at most 3 blocks high.",
        _object_schema("id of the block to stack on"),
        skill("stack_on", lambda a: world.stack_on(a["object_id"])), title="Stack on a block"))
    server.add_tool(Tool(
        "emergency_stop",
        "Stop the robot at once. Every motion command is refused until reset_emergency_stop is called. "
        "Use it whenever something looks unsafe.",
        {
            "type": "object",
            "properties": {"reason": {"type": "string", "description": "why the robot is being stopped"}},
            "additionalProperties": False,
        },
        skill("emergency_stop", lambda a: world.emergency_stop(a.get("reason"))), title="Emergency stop"))
    server.add_tool(Tool(
        "reset_emergency_stop",
        "Clear the emergency stop so the robot can move again. Only call this after a person has confirmed "
        "the cell is safe; confirm must be true.",
        {
            "type": "object",
            "properties": {"confirm": {"type": "boolean", "description": "true once a person has confirmed it is safe"}},
            "required": ["confirm"],
            "additionalProperties": False,
        },
        skill("reset_emergency_stop", lambda a: world.reset_emergency_stop(a["confirm"])),
        title="Clear the emergency stop"))

    server.add_resource(Resource(
        "robot://state", "state", "The current scene, the same data get_state returns.",
        lambda: json.dumps(world.state())))
    server.add_resource(Resource(
        "robot://audit-log", "audit-log", "Every tool call so far, with its arguments and whether it was allowed.",
        lambda: json.dumps(audit)))
    server.context["world"] = world        # for tests and embedding
    server.context["audit"] = audit
    return server
