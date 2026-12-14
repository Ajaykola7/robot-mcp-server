# robot-mcp-server

A Model Context Protocol server that lets a language model operate a simulated pick-and-place robot, with a safety layer between the model and the robot. Connect it to any MCP client and ask for something like "sort the blocks into the bins by colour".

The server is written against the Python standard library only. The MCP layer (JSON-RPC 2.0 over stdio, the initialize handshake, tools and resources) is implemented here from the specification, not pulled in from an SDK.

```
+--------------------------------------------------+
|..................................................|
|.....@.................................:::::::::..|     @  gripper
|.......................................:::::::::..|     R B G  blocks
|..........R............................:::::::::..|     :  bins (red on top, blue below)
|.......................................:::::::::..|     x  keep-out zone: a person works here
|......................B....xxxxxxxxx...:::::::::..|
|...........................xxxxxxxxx..............|
|.......G...................xxxxxxxxx..............|
|...........................xxxxxxxxx..............|
|...........................xxxxxxxxx...:::::::::..|
|............B..............xxxxxxxxx...:::::::::..|
|.................R.........xxxxxxxxx...:::::::::..|
|...........................xxxxxxxxx...:::::::::..|
|...........................xxxxxxxxx...:::::::::..|
|...........................xxxxxxxxx..............|
+--------------------------------------------------+
```

## The idea

A model that can call `move_to(x, y)` can also drive a gripper through the space where a person is standing. So the model never commands the robot directly. It asks for a skill, and the request runs only if it passes every check:

| Check | What happens when it fails |
|---|---|
| Emergency stop is not engaged | Every motion is refused until a person confirms and the stop is reset |
| Target is inside the workspace | Refused |
| Target is not inside a keep-out zone | Refused |
| The straight path to the target does not cross a keep-out zone | Refused, with a hint to route around it |
| Stacks stay at 3 blocks or fewer | Refused |
| Arguments match the tool's schema | Rejected before the robot code is reached |

A refused command changes nothing, and the reason goes back to the model as a tool error it can read and act on:

```
pick          {"object_id": "red_2"}   -> Picked up red_2.
place_in_bin  {"bin": "red_bin"}       -> REFUSED by the safety layer. The straight path from (0.350, 0.450)
                                          to (0.860, 0.130) crosses keep-out zone 'operator_zone' (x 0.55 to
                                          0.70, y 0.20 to 0.60). Go around it: use move_to to reach a
                                          waypoint outside the zone first.
move_to       {"x": 0.5, "y": 0.1}     -> Gripper is at (0.500, 0.100).
place_in_bin  {"bin": "red_bin"}       -> Dropped red_2 into red_bin (2 of 4).
```

Every call, allowed or not, is written to an audit log.

## Quick start

Python 3.9+, no packages to install.

```bash
python3 -m unittest discover -s tests -t .    # 55 tests, under a second
python3 examples/demo_client.py               # a scripted client sorts the blocks over MCP
```

### Connect it to Claude

Claude Desktop: add this to `claude_desktop_config.json`, with the real path, and restart the app.

```json
{
  "mcpServers": {
    "robot": {
      "command": "python3",
      "args": ["/absolute/path/to/robot-mcp-server/server.py"]
    }
  }
}
```

Claude Code:

```bash
claude mcp add robot -- python3 /absolute/path/to/robot-mcp-server/server.py
```

Then ask: "Look at the robot cell and sort the red and blue blocks into their bins."

## Tools

| Tool | Arguments | What it does |
|---|---|---|
| `get_state` | none | The whole scene: gripper, blocks, bins, keep-out zones, emergency stop. Read-only. |
| `move_to` | `x`, `y` | Move the gripper in a straight line. Used for waypoints around a keep-out zone. |
| `pick` | `object_id` | Move to a block and pick it up. |
| `place` | `x`, `y` | Put the held block on the table. |
| `place_in_bin` | `bin` | Drop the held block into a bin. |
| `stack_on` | `object_id` | Put the held block on another block. |
| `emergency_stop` | `reason` (optional) | Latch the stop. Nothing moves afterwards. |
| `reset_emergency_stop` | `confirm` | Clear the stop. `confirm` must be `true`. |

Resources: `robot://state` (the scene) and `robot://audit-log` (every call so far).

## Protocol notes

- **Transport**: one JSON message per line on stdin and stdout. Logs go to stderr, so stdout carries protocol messages only. A test reads every line the server writes and checks this.
- **Versions**: `2025-06-18`, `2025-03-26` and `2024-11-05`. A client that asks for one of these gets it; a client that asks for anything else gets the newest, as the specification requires.
- **Two kinds of failure, kept apart.** A request the server cannot make sense of (unknown method, unknown tool, malformed message) is a JSON-RPC error. A tool call that was understood but refused or impossible comes back as a normal result with `isError: true`. Bad arguments are treated the second way on purpose: the model sees what was wrong and can correct the call.
- **Errors that are bugs** return `Internal error` with no detail. The detail goes to stderr for the operator.
- Notifications never get a reply. Requests before `initialize` are rejected, except `ping`.

## What the tests check

- **Protocol**: handshake, version negotiation, ping, every JSON-RPC error code used (-32700, -32600, -32601, -32602, -32603, -32002), ids echoed unchanged, notifications and client responses ignored, a crashing tool does not leak its error or kill the server
- **Safety**: each refusal, and that a refused command leaves the scene byte-for-byte unchanged; the emergency stop blocks all five motion skills and needs `confirm: true` to clear
- **Robot skills**: pick, place, stack, bins filling up, and a full sort by colour
- **End to end**: `server.py` is started as a real child process and driven over pipes, including bad input in the middle of a session, a clean exit when stdin closes, and the audit log file

## Layout

```
server.py                  entry point: python3 server.py [--audit-log FILE]
robot_mcp/protocol.py      MCP over stdio: JSON-RPC, handshake, tools, resources
robot_mcp/schema.py        the JSON Schema subset used to validate tool arguments
robot_mcp/world.py         the robot cell and the safety layer
robot_mcp/tools.py         the cell exposed as MCP tools, with the audit log
robot_mcp/client.py        a minimal stdio client, used by the demo and the tests
robot_mcp/render.py        text picture of the scene
examples/demo_client.py    scripted session
tests/                     55 unit and end-to-end tests
```

## Limits

- The robot is simulated and moves instantly. There are no dynamics, speeds or sensors.
- Collision checking is against keep-out zones only. The gripper is assumed to travel above everything on the table.
- stdio transport only. No HTTP transport, prompts, sampling or progress notifications.
- It is tested with the client in this repo, which is written from the same specification. It has not yet been tested with a third-party client such as Claude Desktop or Claude Code.

## How it was built

Built with [Claude Code](https://claude.com/claude-code), an AI coding agent, as a pair programmer. Every number in this README comes from running the code in this repository.

## License

MIT. See [LICENSE](LICENSE).
