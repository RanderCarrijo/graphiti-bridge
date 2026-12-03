"""Regression coverage for malformed MCP payloads, without binding a socket."""

from email.message import Message
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bridge.mcp import MCP, ProtocolError, decode_rpc
from bridge.server import Handler


GROUP = "test-project"
FACT = {"uuid": "fixture-fact", "group_id": GROUP, "fact": "Test fixture",
        "valid_at": "2026-01-01T00:00:00Z", "invalid_at": None}
TOOL = {"tools": [{"name": "search_memory_facts", "inputSchema": {
    "type": "object", "properties": {"group_ids": {"type": "array"}}}}]}


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.client = MCP("http://127.0.0.1:18000/mcp/")

    def test_workflow_health_matches_canonical_vault_and_reports_database_failure(self):
        with TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault"
            vault.mkdir()
            health = {
                "service": "graphiti-mcp",
                "database": {"ok": True, "error": "provider detail"},
                "obsidian_sync": {"vault_path": str(vault), "enabled": True, "vault_writable": True},
                "obsidian_raw_watcher": {"enabled": True, "running": True, "raw_dir_exists": True},
            }
            with patch("bridge.mcp.http.client.HTTPConnection") as client:
                connection = client.return_value
                response = connection.getresponse.return_value
                response.headers = {"Content-Type": "application/json"}
                response.read.return_value = json.dumps(health).encode()
                response.status = 200
                self.assertEqual(self.client.workflow_health(vault), {
                    "database": "healthy", "projection": "enabled", "ingestion": "running",
                })
                self.assertIsNone(self.client.workflow_health(vault.parent))
                response.status = 503
                self.assertEqual(self.client.workflow_health(vault), {
                    "database": "unavailable", "projection": "unavailable", "ingestion": "unavailable",
                })

    def test_invalid_tool_schema_and_cursor(self):
        for props in (None, [], 42, "group_ids"):
            with self.subTest(props=props), patch.object(self.client, "rpc", return_value={
                "tools": [{"name": "search_memory_facts", "inputSchema": {"properties": props}}]
            }):
                with self.assertRaises(ProtocolError):
                    self.client.search_tool()
        for cursor in ([], {}, 1, "", "repeated"):
            with self.subTest(cursor=cursor), patch.object(self.client, "rpc", return_value={
                "tools": [], "nextCursor": cursor
            }):
                with self.assertRaises(ProtocolError):
                    self.client.search_tool()

    def test_strict_rpc_envelope(self):
        for body in (
            b'{"jsonrpc":"2.0","id":true,"result":{}}',
            b'{"jsonrpc":"2.0","id":1,"result":{"x":NaN}}',
            b'{"jsonrpc":"2.0","id":1,"result":{},"result":{}}',
            b'[' * 2000 + b']' * 2000,
        ):
            with self.subTest(body=body[:90]), self.assertRaises(ProtocolError):
                decode_rpc(body, "application/json", 1)

    def handler(self, method="POST", payload=None):
        handler = Handler.__new__(Handler)
        handler.server = SimpleNamespace(server_port=18180, token="a" * 48,
            vault_id="test-vault", groups=(GROUP,), endpoint="http://127.0.0.1:18000/mcp/")
        handler.path = "/v1/search" if method == "POST" else "/v1/status"
        handler.headers = Message()
        handler.headers["Host"] = "127.0.0.1:18180"
        handler.headers["Authorization"] = "Bearer " + handler.server.token
        handler.headers["Content-Type"] = "application/json"
        body = payload if payload is not None else json.dumps({
            "vault_id": "test-vault", "group_id": GROUP, "query": "test", "limit": 1
        }).encode()
        handler.headers["Content-Length"] = str(len(body))
        handler.rfile = BytesIO(body)
        handler.respond = Mock()
        return handler

    def invoke(self, replies, method="POST"):
        handler = self.handler(method)
        with patch.object(MCP, "__enter__", return_value=self.client), patch.object(
            self.client, "rpc", side_effect=replies
        ):
            if method == "POST":
                handler.do_POST()
            else:
                handler.do_GET()
        self.assertEqual(handler.respond.call_count, 1)
        return handler.respond.call_args.args

    def test_t13_malformed_upstream_returns_502(self):
        invalid = [
            {"content": None}, {"content": 42}, {"content": {}},
            {"content": "not a list"}, {"content": [None]},
            {"content": [{"type": "text", "text": "{} trailing"}]},
            {"content": [{"type": "text", "text": '{"facts":[],"facts":[]}'}]},
            {"isError": "false", "structuredContent": {"facts": []}},
            {"structuredContent": {"facts": None}},
            {"structuredContent": {"facts": [dict(FACT, valid_at=[]) ]}},
            {"structuredContent": {"facts": [dict(FACT, invalid_at="invalid")]}},
            {"structuredContent": {"facts": [dict(FACT, expired_at="2026-02-30T00:00:00Z")]}},
            {"structuredContent": {"facts": [FACT, dict(FACT, group_id="other")]}},
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                self.assertEqual(self.invoke([TOOL, payload]), (502, {"error": "Upstream search unavailable"}))
        invalid_schema = {"tools": [{"name": "search_memory_facts", "inputSchema": {"properties": None}}]}
        self.assertEqual(self.invoke([invalid_schema]), (502, {"error": "Upstream search unavailable"}))
        code, body = self.invoke([invalid_schema], method="GET")
        self.assertEqual(code, 200)
        self.assertFalse(body["capabilities"]["search"])

    def test_valid_structured_and_text_payloads_still_work(self):
        for payload in (
            {"structuredContent": {"facts": [FACT]}},
            {"content": [{"type": "text", "text": json.dumps({"facts": [FACT]})}]},
        ):
            with self.subTest(payload=payload):
                code, body = self.invoke([TOOL, payload])
                self.assertEqual(code, 200)
                self.assertEqual(body["facts"][0]["uuid"], FACT["uuid"])

    def test_malformed_client_json_returns_400(self):
        for payload in (b'{"query":NaN}', b'{"query":"a","query":"b"}', b'[' * 2000 + b']' * 2000):
            with self.subTest(payload=payload[:50]):
                handler = self.handler(payload=payload)
                handler.do_POST()
                handler.respond.assert_called_once_with(400, {"error": "Invalid request"})


if __name__ == "__main__":
    unittest.main()
