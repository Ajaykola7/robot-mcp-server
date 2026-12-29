"""Protocol behaviour, tested in process by handing messages to the server."""
import io
import json
import unittest

from robot_mcp import SUPPORTED_VERSIONS, McpServer, Tool, build_server

INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}


def request(server, method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return server.handle_message(message)


def ready_server():
    server = build_server()
    request(server, "initialize", INIT)
    server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return server


def call(server, name, arguments=None):
    reply = request(server, "tools/call", {"name": name, "arguments": arguments or {}})
    result = reply["result"]
    return result["content"][0]["text"], result["isError"]


class Lifecycle(unittest.TestCase):
    def test_initialize(self):
        server = build_server()
        reply = request(server, "initialize", INIT, request_id=7)
        self.assertEqual(reply["jsonrpc"], "2.0")
        self.assertEqual(reply["id"], 7)
        result = reply["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"], {"name": "robot-mcp-server", "version": "1.0.0"})
        self.assertIn("tools", result["capabilities"])
        self.assertIn("resources", result["capabilities"])
        self.assertIn("get_state", result["instructions"])
        self.assertEqual(server.client_info, {"name": "test", "version": "0"})

    def test_version_negotiation(self):
        for version in SUPPORTED_VERSIONS:
            reply = request(build_server(), "initialize", dict(INIT, protocolVersion=version))
            self.assertEqual(reply["result"]["protocolVersion"], version)       # supported: echoed back
        for version in ("2099-01-01", "1.0", ""):
            reply = request(build_server(), "initialize", dict(INIT, protocolVersion=version))
            self.assertEqual(reply["result"]["protocolVersion"], SUPPORTED_VERSIONS[0])   # else: the newest

    def test_initialize_needs_a_version(self):
        for params in ({}, {"protocolVersion": 20250618}, None):
            reply = request(build_server(), "initialize", params)
            self.assertEqual(reply["error"]["code"], -32602)

    def test_ping_works_before_and_after_initialize(self):
        server = build_server()
        self.assertEqual(request(server, "ping")["result"], {})
        request(server, "initialize", INIT)
        self.assertEqual(request(server, "ping", request_id="abc"), {"jsonrpc": "2.0", "id": "abc", "result": {}})

    def test_requests_before_initialize_are_rejected(self):
        server = build_server()
        for method in ("tools/list", "tools/call", "resources/list", "resources/templates/list", "resources/read"):
            reply = request(server, method, {})
            self.assertEqual(reply["error"]["code"], -32600)
            self.assertIn("initialize", reply["error"]["message"])

    def test_notifications_get_no_reply(self):
        server = build_server()
        for method in ("notifications/initialized", "notifications/cancelled", "notifications/unknown", "tools/list"):
            self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "method": method}))
            self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "method": method, "params": {"x": 1}}))

    def test_responses_from_the_client_are_ignored(self):
        server = ready_server()
        self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "id": 5, "result": {}}))
        self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "id": 5, "error": {"code": 1, "message": "x"}}))


class JsonRpcErrors(unittest.TestCase):
    def test_parse_error(self):
        server = ready_server()
        for line in ("{not json", "", "[1, 2", '{"jsonrpc": "2.0", "id": 1, "method": }'):
            reply = json.loads(server.handle_line(line))
            self.assertEqual(reply["error"]["code"], -32700)
            self.assertIsNone(reply["id"])

    def test_deeply_nested_json_is_a_parse_error_not_a_crash(self):
        out = io.StringIO()
        lines = "[" * 100000 + "\n" + json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
        build_server().serve(io.StringIO(lines), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1], {"jsonrpc": "2.0", "id": 1, "result": {}})      # still serving

    def test_invalid_requests(self):
        server = ready_server()
        cases = [
            42, "hello", None, True,
            [],                                                     # batches are not supported
            [{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
            {"id": 1, "method": "ping"},                            # no jsonrpc
            {"jsonrpc": "1.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": 1},                            # no method
            {"jsonrpc": "2.0", "id": 1, "method": 5},
            {"jsonrpc": "2.0", "id": None, "method": "ping"},       # null id
            {"jsonrpc": "2.0", "id": True, "method": "ping"},
            {"jsonrpc": "2.0", "id": {"a": 1}, "method": "ping"},
        ]
        for message in cases:
            reply = server.handle_message(message)
            self.assertEqual(reply["error"]["code"], -32600, message)
            self.assertEqual(reply["jsonrpc"], "2.0")

    def test_unknown_method(self):
        server = ready_server()
        for method in ("prompts/list", "tools/delete", "nonsense", ""):
            reply = request(server, method)
            self.assertEqual(reply["error"]["code"], -32601)
            self.assertEqual(reply["id"], 1)

    def test_params_must_be_an_object(self):
        server = ready_server()
        for params in ([1, 2], "x", 5):
            self.assertEqual(request(server, "tools/list", params)["error"]["code"], -32602)

    def test_ids_are_echoed_unchanged(self):
        server = ready_server()
        for request_id in (0, 1, -5, 123456789012, "abc", "", 1.5):
            self.assertEqual(request(server, "ping", request_id=request_id)["id"], request_id)

    def test_a_crashing_handler_does_not_leak_or_kill_the_server(self):
        log = io.StringIO()
        server = McpServer("t", "0", log=log)

        def boom(arguments):
            raise KeyError("secret detail")

        server.add_tool(Tool("boom", "always fails", {"type": "object", "properties": {}}, boom))
        request(server, "initialize", INIT)
        reply = request(server, "tools/call", {"name": "boom"})
        self.assertEqual(reply["error"], {"code": -32603, "message": "Internal error"})
        self.assertIn("secret detail", log.getvalue())              # logged for the operator only
        self.assertEqual(request(server, "ping")["result"], {})     # still alive

    def test_duplicate_registration(self):
        server = McpServer("t", "0")
        tool = Tool("a", "d", {"type": "object", "properties": {}}, lambda a: "ok")
        server.add_tool(tool)
        with self.assertRaises(ValueError):
            server.add_tool(tool)


class Tools(unittest.TestCase):
    def setUp(self):
        self.server = ready_server()

    def test_list(self):
        tools = request(self.server, "tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], [
            "get_state", "move_to", "pick", "place", "place_in_bin", "stack_on",
            "emergency_stop", "reset_emergency_stop"])
        for tool in tools:
            self.assertTrue(tool["description"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIn("properties", tool["inputSchema"])
            for name in tool["inputSchema"].get("required", []):
                self.assertIn(name, tool["inputSchema"]["properties"])
            self.assertIsInstance(tool["annotations"]["readOnlyHint"], bool)
        read_only = [t["name"] for t in tools if t["annotations"]["readOnlyHint"]]
        self.assertEqual(read_only, ["get_state"])
        json.dumps(tools)                                           # the whole listing is plain JSON

    def test_successful_call(self):
        text, is_error = call(self.server, "pick", {"object_id": "red_1"})
        self.assertFalse(is_error)
        payload = json.loads(text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["gripper"], {"x": 0.2, "y": 0.15, "holding": "red_1"})

    def test_get_state(self):
        text, is_error = call(self.server, "get_state")
        self.assertFalse(is_error)
        self.assertEqual(len(json.loads(text)["objects"]), 5)
        # A call with no "arguments" key at all is fine for a tool that takes none.
        reply = request(self.server, "tools/call", {"name": "get_state"})
        self.assertFalse(reply["result"]["isError"])

    def test_refusal_is_a_tool_error_the_model_can_read(self):
        call(self.server, "pick", {"object_id": "red_2"})
        text, is_error = call(self.server, "place_in_bin", {"bin": "blue_bin"})
        self.assertTrue(is_error)
        self.assertTrue(text.startswith("REFUSED by the safety layer."))
        self.assertIn("move_to", text)
        text, is_error = call(self.server, "pick", {"object_id": "blue_1"})
        self.assertTrue(is_error)
        self.assertTrue(text.startswith("Not possible."))

    def test_bad_arguments_are_tool_errors(self):
        cases = [
            ("pick", {}),                               # missing
            ("pick", {"object_id": 5}),                 # wrong type
            ("pick", {"object_id": ""}),                # empty
            ("pick", {"object_id": "red_1", "force": True}),    # unknown field
            ("move_to", {"x": "0.5", "y": 0.1}),
            ("move_to", {"x": 0.5}),
            ("reset_emergency_stop", {"confirm": "yes"}),
            ("reset_emergency_stop", {"confirm": 1}),
        ]
        for name, arguments in cases:
            text, is_error = call(self.server, name, arguments)
            self.assertTrue(is_error, (name, arguments))
            self.assertTrue(text.startswith("Invalid arguments:"), text)
        # None of those moved the robot.
        self.assertEqual(self.server.context["world"].moves, 0)

    def test_unknown_tool_and_malformed_calls_are_protocol_errors(self):
        for params in ({"name": "fly"}, {"arguments": {}}, {"name": 5}, {"name": "pick", "arguments": [1]},
                       {"name": "pick", "arguments": "red_1"}):
            reply = request(self.server, "tools/call", params)
            self.assertEqual(reply["error"]["code"], -32602, params)
        self.assertIn("Unknown tool: fly", request(self.server, "tools/call", {"name": "fly"})["error"]["message"])

    def test_emergency_stop_through_the_protocol(self):
        text, is_error = call(self.server, "emergency_stop", {"reason": "person in the cell"})
        self.assertFalse(is_error)
        self.assertTrue(json.loads(text)["emergency_stop"])
        text, is_error = call(self.server, "pick", {"object_id": "red_1"})
        self.assertTrue(is_error)
        self.assertIn("Emergency stop is engaged (person in the cell)", text)
        text, is_error = call(self.server, "reset_emergency_stop", {"confirm": False})
        self.assertTrue(is_error)
        text, is_error = call(self.server, "reset_emergency_stop", {"confirm": True})
        self.assertFalse(is_error)
        self.assertFalse(call(self.server, "pick", {"object_id": "red_1"})[1])


class Resources(unittest.TestCase):
    def setUp(self):
        self.server = ready_server()

    def test_list(self):
        resources = request(self.server, "resources/list")["result"]["resources"]
        self.assertEqual([r["uri"] for r in resources], ["robot://state", "robot://audit-log"])
        for resource in resources:
            self.assertEqual(resource["mimeType"], "application/json")
            self.assertTrue(resource["name"] and resource["description"])

    def test_templates_list_is_empty(self):
        # Clients that see the resources capability may ask for templates too.
        self.assertEqual(request(self.server, "resources/templates/list")["result"], {"resourceTemplates": []})

    def test_read_state(self):
        reply = request(self.server, "resources/read", {"uri": "robot://state"})
        content = reply["result"]["contents"][0]
        self.assertEqual(content["uri"], "robot://state")
        self.assertEqual(json.loads(content["text"])["gripper"]["holding"], None)

    def test_audit_log_records_everything(self):
        call(self.server, "get_state")
        call(self.server, "pick", {"object_id": "red_2"})
        call(self.server, "place_in_bin", {"bin": "blue_bin"})          # refused
        call(self.server, "pick", {"object_id": "nope"})                 # not possible
        call(self.server, "pick", {"object_id": 5})                      # invalid: never reaches the robot
        reply = request(self.server, "resources/read", {"uri": "robot://audit-log"})
        log = json.loads(reply["result"]["contents"][0]["text"])
        self.assertEqual([(e["seq"], e["tool"], e["ok"]) for e in log], [
            (1, "get_state", True), (2, "pick", True), (3, "place_in_bin", False), (4, "pick", False)])
        self.assertTrue(log[2]["detail"].startswith("refused:"))
        self.assertTrue(log[3]["detail"].startswith("not possible:"))
        self.assertEqual(log[1]["arguments"], {"object_id": "red_2"})
        self.assertEqual(self.server.context["world"].refusals, 1)

    def test_unknown_resource(self):
        reply = request(self.server, "resources/read", {"uri": "robot://nope"})
        self.assertEqual(reply["error"]["code"], -32002)
        self.assertEqual(reply["error"]["data"], {"uri": "robot://nope"})
        self.assertEqual(request(self.server, "resources/read", {})["error"]["code"], -32602)


class Transport(unittest.TestCase):
    def test_serve_reads_lines_and_writes_one_reply_per_request(self):
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "",
            "   ",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            "not json",
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}),
        ]
        out = io.StringIO()
        build_server().serve(io.StringIO("\n".join(lines) + "\n"), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r.get("id") for r in replies], [1, 2, None, 3])
        self.assertEqual(replies[2]["error"]["code"], -32700)
        # One message per line, and nothing else on the stream.
        self.assertEqual(out.getvalue().count("\n"), 4)


if __name__ == "__main__":
    unittest.main()
