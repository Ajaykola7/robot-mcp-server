"""A minimal MCP client over stdio, for the demo and the end-to-end tests.

It starts a server as a child process and talks to it the way a real client
does: one JSON message per line on the child's stdin and stdout.
"""
from __future__ import annotations

import json
import queue
import subprocess
import threading
from typing import Any, List, Optional, Tuple


class StdioClient:
    def __init__(self, command: List[str], cwd: Optional[str] = None):
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, cwd=cwd)
        self.stdout_lines: List[str] = []       # every raw line the server wrote to stdout
        self.stderr_lines: List[str] = []
        self._messages: "queue.Queue[str]" = queue.Queue()
        self._next_id = 0
        for stream, sink, forward in ((self.process.stdout, self.stdout_lines, True),
                                      (self.process.stderr, self.stderr_lines, False)):
            threading.Thread(target=self._drain, args=(stream, sink, forward), daemon=True).start()

    def _drain(self, stream, sink: List[str], forward: bool) -> None:
        for line in stream:
            sink.append(line)
            if forward:
                self._messages.put(line)

    # ---- raw access -----------------------------------------------------
    def send_line(self, line: str) -> None:
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()

    def read_message(self, timeout: float = 10.0) -> dict:
        try:
            line = self._messages.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("no reply from the server within %.1f s" % timeout)
        return json.loads(line)

    def expect_silence(self, wait: float = 0.3) -> bool:
        """True if the server sends nothing for `wait` seconds."""
        try:
            self._messages.get(timeout=wait)
        except queue.Empty:
            return True
        return False

    # ---- JSON-RPC -------------------------------------------------------
    def request(self, method: str, params: Optional[dict] = None) -> dict:
        """Send a request and return the whole response message."""
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send_line(json.dumps(message))
        reply = self.read_message()
        if reply.get("id") != self._next_id:
            raise RuntimeError("reply id %r does not match request id %r" % (reply.get("id"), self._next_id))
        return reply

    def notify(self, method: str, params: Optional[dict] = None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send_line(json.dumps(message))

    # ---- MCP ------------------------------------------------------------
    def initialize(self, protocol_version: str = "2025-06-18") -> dict:
        reply = self.request("initialize", {
            "protocolVersion": protocol_version,
            "capabilities": {},
            "clientInfo": {"name": "robot-mcp-demo-client", "version": "1.0.0"},
        })
        self.notify("notifications/initialized")
        return reply["result"]

    def list_tools(self) -> List[dict]:
        return self.request("tools/list")["result"]["tools"]

    def call_tool(self, name: str, arguments: Optional[dict] = None) -> Tuple[Any, bool]:
        """Call a tool. Returns (payload, is_error); the payload is decoded
        from JSON when the tool returned JSON, otherwise it is the text."""
        reply = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        if "error" in reply:
            raise RuntimeError("protocol error %s: %s" % (reply["error"]["code"], reply["error"]["message"]))
        result = reply["result"]
        text = result["content"][0]["text"]
        try:
            payload = json.loads(text)
        except ValueError:
            payload = text
        return payload, bool(result.get("isError"))

    def close(self, timeout: float = 10.0) -> int:
        """Close the server's input, which is how a stdio client shuts it down."""
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        for stream in (self.process.stdout, self.process.stderr):
            stream.close()
        return self.process.returncode

    def __enter__(self) -> "StdioClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
