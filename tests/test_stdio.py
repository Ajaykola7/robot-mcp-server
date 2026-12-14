"""End to end: start server.py as a real child process and talk to it over pipes."""
import json
import os
import sys
import tempfile
import unittest

from robot_mcp.client import StdioClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = [sys.executable, os.path.join(ROOT, "server.py")]


class StdioSession(unittest.TestCase):
    def test_full_session(self):
        with StdioClient(SERVER) as client:
            info = client.initialize()
            self.assertEqual(info["protocolVersion"], "2025-06-18")
            self.assertEqual(info["serverInfo"]["name"], "robot-mcp-server")

            names = [tool["name"] for tool in client.list_tools()]
            self.assertIn("pick", names)
            self.assertEqual(len(names), 8)

            state, is_error = client.call_tool("get_state")
            self.assertFalse(is_error)
            self.assertEqual(len(state["objects"]), 5)

            # The direct route is refused, the route round the zone works.
            self.assertFalse(client.call_tool("pick", {"object_id": "red_2"})[1])
            text, is_error = client.call_tool("place_in_bin", {"bin": "red_bin"})
            self.assertTrue(is_error)
            self.assertIn("crosses keep-out zone", text)
            self.assertFalse(client.call_tool("move_to", {"x": 0.5, "y": 0.1})[1])
            payload, is_error = client.call_tool("place_in_bin", {"bin": "red_bin"})
            self.assertFalse(is_error)
            self.assertIn("Dropped red_2 into red_bin", payload["message"])

            state, _ = client.call_tool("get_state")
            self.assertEqual(state["bins"][0]["contents"], ["red_2"])
            self.assertEqual(state["stats"]["refusals"], 1)
            code = client.close()
        self.assertEqual(code, 0)
        # stdout carried protocol messages and nothing else.
        for line in client.stdout_lines:
            message = json.loads(line)
            self.assertEqual(message["jsonrpc"], "2.0")
            self.assertTrue("result" in message or "error" in message)
        self.assertIn("listening on stdio", "".join(client.stderr_lines))

    def test_sorting_task_over_the_wire(self):
        plan = [
            ("pick", {"object_id": "red_1"}), ("place_in_bin", {"bin": "red_bin"}),
            ("move_to", {"x": 0.75, "y": 0.10}), ("move_to", {"x": 0.50, "y": 0.10}),
            ("pick", {"object_id": "red_2"}), ("move_to", {"x": 0.50, "y": 0.10}),
            ("place_in_bin", {"bin": "red_bin"}), ("move_to", {"x": 0.50, "y": 0.10}),
            ("pick", {"object_id": "blue_2"}), ("move_to", {"x": 0.75, "y": 0.10}),
            ("place_in_bin", {"bin": "blue_bin"}), ("move_to", {"x": 0.75, "y": 0.10}),
            ("move_to", {"x": 0.50, "y": 0.10}), ("pick", {"object_id": "blue_1"}),
            ("move_to", {"x": 0.50, "y": 0.10}), ("move_to", {"x": 0.75, "y": 0.10}),
            ("place_in_bin", {"bin": "blue_bin"}),
        ]
        with StdioClient(SERVER) as client:
            client.initialize()
            for name, arguments in plan:
                payload, is_error = client.call_tool(name, arguments)
                self.assertFalse(is_error, "%s %s -> %s" % (name, arguments, payload))
            state, _ = client.call_tool("get_state")
        bins = {b["name"]: sorted(b["contents"]) for b in state["bins"]}
        self.assertEqual(bins, {"red_bin": ["red_1", "red_2"], "blue_bin": ["blue_1", "blue_2"]})
        self.assertEqual(state["stats"]["refusals"], 0)

    def test_bad_input_does_not_break_the_stream(self):
        with StdioClient(SERVER) as client:
            client.send_line("this is not json")
            self.assertEqual(client.read_message()["error"]["code"], -32700)
            client.send_line(json.dumps([1, 2, 3]))
            self.assertEqual(client.read_message()["error"]["code"], -32600)
            client.send_line("")                                    # blank lines are skipped
            client.notify("notifications/initialized")              # notifications get no reply
            self.assertTrue(client.expect_silence())
            self.assertEqual(client.request("tools/list")["error"]["code"], -32600)     # not initialized yet
            client.initialize()
            self.assertEqual(client.request("no/such/method")["error"]["code"], -32601)
            self.assertEqual(client.request("ping")["result"], {})
            self.assertEqual(client.close(), 0)

    def test_newer_client_version_is_negotiated_down(self):
        with StdioClient(SERVER) as client:
            self.assertEqual(client.initialize("2099-12-31")["protocolVersion"], "2025-06-18")
            self.assertEqual(client.initialize("2024-11-05")["protocolVersion"], "2024-11-05")

    def test_audit_log_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "audit.jsonl")
            with StdioClient(SERVER + ["--audit-log", path]) as client:
                client.initialize()
                client.call_tool("pick", {"object_id": "red_2"})
                client.call_tool("place_in_bin", {"bin": "blue_bin"})
                client.call_tool("emergency_stop", {"reason": "test"})
            with open(path) as f:
                entries = [json.loads(line) for line in f]
        self.assertEqual([(e["tool"], e["ok"]) for e in entries],
                         [("pick", True), ("place_in_bin", False), ("emergency_stop", True)])
        self.assertEqual(entries[2]["arguments"], {"reason": "test"})


if __name__ == "__main__":
    unittest.main()
