"""A Model Context Protocol server over stdio, on the standard library alone.

MCP is JSON-RPC 2.0. Over stdio each message is one line of JSON. This module
implements the parts a tool server needs: the initialize handshake with
version negotiation, ping, tools/list, tools/call, resources/list,
resources/templates/list and resources/read. It knows nothing about robots.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, IO, Optional

from .schema import validate

# Newest first. A client asking for a version in this list gets it back;
# anything else gets the newest one, as the specification requires.
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002


class RpcError(Exception):
    """A protocol-level failure, sent back as a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ToolError(Exception):
    """A tool ran and could not do what was asked.

    This is reported inside a normal result with isError set, so the model
    reads the reason and can try something else.
    """


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], Any]          # returns something JSON-serialisable
    title: Optional[str] = None
    read_only: bool = False

    def describe(self) -> dict:
        out = {"name": self.name, "description": self.description, "inputSchema": self.input_schema}
        if self.title:
            out["title"] = self.title
        out["annotations"] = {
            "readOnlyHint": self.read_only,
            "destructiveHint": False,
            "idempotentHint": self.read_only,
            "openWorldHint": False,
        }
        return out


@dataclass
class Resource:
    uri: str
    name: str
    description: str
    read: Callable[[], str]
    mime_type: str = "application/json"

    def describe(self) -> dict:
        return {"uri": self.uri, "name": self.name, "description": self.description, "mimeType": self.mime_type}


def _valid_id(value: Any) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


@dataclass
class McpServer:
    name: str
    version: str
    instructions: Optional[str] = None
    tools: Dict[str, Tool] = field(default_factory=dict)
    resources: Dict[str, Resource] = field(default_factory=dict)
    initialized: bool = False
    protocol_version: Optional[str] = None
    client_info: Optional[dict] = None
    log: IO[str] = field(default_factory=lambda: sys.stderr)
    context: Dict[str, Any] = field(default_factory=dict)      # whatever the tools want to share

    def add_tool(self, tool: Tool) -> None:
        if tool.name in self.tools:
            raise ValueError("duplicate tool %r" % tool.name)
        self.tools[tool.name] = tool

    def add_resource(self, resource: Resource) -> None:
        if resource.uri in self.resources:
            raise ValueError("duplicate resource %r" % resource.uri)
        self.resources[resource.uri] = resource

    # ---- transport ------------------------------------------------------
    def serve(self, reader: IO[str], writer: IO[str]) -> None:
        """Read one JSON message per line until the input closes."""
        for line in reader:
            if not line.strip():
                continue
            reply = self.handle_line(line)
            if reply is not None:
                writer.write(reply + "\n")
                writer.flush()

    def handle_line(self, line: str) -> Optional[str]:
        try:
            message = json.loads(line)
        except ValueError:
            return json.dumps(_error(None, PARSE_ERROR, "Parse error: the line is not valid JSON"))
        except RecursionError:          # nested deeper than Python's stack allows; must not stop the server
            return json.dumps(_error(None, PARSE_ERROR, "Parse error: the JSON is nested too deeply"))
        reply = self.handle_message(message)
        return None if reply is None else json.dumps(reply)

    # ---- JSON-RPC -------------------------------------------------------
    def handle_message(self, message: Any) -> Optional[dict]:
        """Handle one decoded message. Returns the response, or None when the
        message was a notification or a response and needs no reply."""
        if isinstance(message, list):
            return _error(None, INVALID_REQUEST, "Batched messages are not supported")
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "A message must be a JSON object")

        has_id = "id" in message
        request_id = message.get("id")
        if has_id and not _valid_id(request_id):
            return _error(None, INVALID_REQUEST, "id must be a string or a number")
        if message.get("jsonrpc") != "2.0":
            return _error(request_id, INVALID_REQUEST, 'jsonrpc must be "2.0"')

        if "method" not in message:
            if "result" in message or "error" in message:
                return None                     # a response to something; this server sends no requests
            return _error(request_id, INVALID_REQUEST, "A message needs a method")
        method = message["method"]
        if not isinstance(method, str):
            return _error(request_id, INVALID_REQUEST, "method must be a string")

        params = message.get("params", {})
        if not has_id:
            # A notification (notifications/initialized, notifications/cancelled, ...)
            # never gets a reply, not even an error.
            return None

        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            return {"jsonrpc": "2.0", "id": request_id, "result": self._dispatch(method, params)}
        except RpcError as error:
            return _error(request_id, error.code, error.message, error.data)
        except Exception as error:      # a bug in a handler must not take the server down
            print("internal error in %s: %r" % (method, error), file=self.log)
            return _error(request_id, INTERNAL_ERROR, "Internal error")

    def _dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        handlers = {
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
            "resources/list": self._resources_list,
            "resources/templates/list": lambda params: {"resourceTemplates": []},
            "resources/read": self._resources_read,
        }
        if method not in handlers:
            raise RpcError(METHOD_NOT_FOUND, "Method not found: %s" % method)
        if not self.initialized:
            raise RpcError(INVALID_REQUEST, "Server not initialized: send initialize first")
        return handlers[method](params)

    # ---- MCP methods ----------------------------------------------------
    def _initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            raise RpcError(INVALID_PARAMS, "initialize needs a protocolVersion string")
        self.protocol_version = requested if requested in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        client_info = params.get("clientInfo")
        self.client_info = client_info if isinstance(client_info, dict) else None
        self.initialized = True
        result = {
            "protocolVersion": self.protocol_version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": {"name": self.name, "version": self.version},
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return result

    def _tools_list(self, params: dict) -> dict:
        return {"tools": [tool.describe() for tool in self.tools.values()]}

    def _tools_call(self, params: dict) -> dict:
        name = params.get("name")
        if not isinstance(name, str):
            raise RpcError(INVALID_PARAMS, "tools/call needs a tool name")
        tool = self.tools.get(name)
        if tool is None:
            raise RpcError(INVALID_PARAMS, "Unknown tool: %s" % name)
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")

        # Bad arguments come back as a tool error, not a protocol error, so
        # the model sees what was wrong and can correct the call.
        problems = validate(arguments, tool.input_schema)
        if problems:
            return _tool_result("Invalid arguments: " + "; ".join(problems), is_error=True)
        try:
            payload = tool.handler(arguments)
        except ToolError as error:
            return _tool_result(str(error), is_error=True)
        return _tool_result(payload if isinstance(payload, str) else json.dumps(payload))

    def _resources_list(self, params: dict) -> dict:
        return {"resources": [resource.describe() for resource in self.resources.values()]}

    def _resources_read(self, params: dict) -> dict:
        uri = params.get("uri")
        if not isinstance(uri, str):
            raise RpcError(INVALID_PARAMS, "resources/read needs a uri")
        resource = self.resources.get(uri)
        if resource is None:
            raise RpcError(RESOURCE_NOT_FOUND, "Resource not found", {"uri": uri})
        return {"contents": [{"uri": uri, "mimeType": resource.mime_type, "text": resource.read()}]}


def _error(request_id: Any, code: int, message: str, data: Any = None) -> dict:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _tool_result(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}
