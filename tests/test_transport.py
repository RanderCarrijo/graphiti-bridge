"""Exercise the real HTTP client and authenticated bridge against a protocol fixture."""

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from tempfile import TemporaryDirectory
import threading
import unittest

from bridge.server import BridgeServer


class FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, payload=None, sse=False):
        body = b"" if payload is None else json.dumps(payload).encode()
        if sse:
            body = b"event: message\r\ndata: " + body + b"\r\n\r\n"
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.send_header("Content-Length", str(len(body)))
        if payload and payload.get("id") == 0:
            self.send_header("Mcp-Session-Id", "fixture-session")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health" or self.headers.get("Authorization") is not None:
            self.reply(400)
            return
        self.reply(200, {"service": "graphiti-mcp", "database": {"ok": True, "error": "internal"},
                         "obsidian_sync": {"vault_path": self.server.vault_path, "enabled": True,
                                           "vault_writable": True},
                         "obsidian_raw_watcher": {"enabled": True, "running": True, "raw_dir_exists": True}})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = payload["method"]
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}}
        else:
            if self.headers.get("Mcp-Session-Id") != "fixture-session":
                self.reply(400)
                return
            if method == "notifications/initialized":
                self.reply(202)
                return
            if method == "tools/list":
                result = {"tools": [{"name": "search_memory_facts", "inputSchema": {
                    "type": "object", "properties": {"group_ids": {"type": "array"}}}}]}
            elif method == "tools/call":
                args = payload["params"]["arguments"]
                if args["group_ids"] != ["test-project"]:
                    self.reply(400)
                    return
                archived = {"uuid": "fixture-fact", "group_id": "test-project",
                            "fact": "An archived design was replaced.", "valid_at": "2000-01-01T00:00:00Z",
                            "invalid_at": "2000-02-01T00:00:00Z"}
                facts = [dict(archived, uuid=f"archived-{i}") for i in range(30)]
                facts[0] = archived
                facts.extend([
                    dict(archived, uuid="expired", invalid_at=None, expired_at="2000-02-01T00:00:00Z"),
                    dict(archived, uuid="scheduled", invalid_at=None, valid_at="9999-01-01T00:00:00Z"),
                    dict(archived, uuid="active", invalid_at=None, valid_at=None),
                ])
                if args["query"] == "archive":
                    facts = [dict(archived, uuid=f"archived-{i}") for i in range(101)]
                result = {"structuredContent": {"facts": facts[:args["max_facts"]]}}
            else:
                self.reply(400)
                return
        self.reply(200, {"jsonrpc": "2.0", "id": payload["id"], "result": result},
                   sse=method == "tools/call")

    def do_DELETE(self):
        self.reply(204)


class TransportTests(unittest.TestCase):
    def test_authenticated_search_over_actual_http(self):
        vault = TemporaryDirectory()
        self.addCleanup(vault.cleanup)
        upstream = HTTPServer(("127.0.0.1", 0), FixtureHandler)
        upstream.vault_path = vault.name
        token = "b" * 48
        bridge = BridgeServer(0, token, "test-vault", ["test-project"],
                              "http://127.0.0.1:" + str(upstream.server_port) + "/mcp/",
                              workflow_vault=vault.name)
        servers = [upstream, bridge]
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
        for thread in threads:
            thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", bridge.server_port, timeout=10)
        try:
            conn.request("GET", "/v1/status", headers={"Authorization": "Bearer " + token})
            status = conn.getresponse()
            self.assertEqual(status.status, 200)
            payload = json.loads(status.read())
            self.assertEqual(payload["workflow"], {"database": "healthy", "projection": "enabled",
                                                   "ingestion": "running"})
            self.assertFalse(payload["capabilities"]["projection"])
            self.assertFalse(payload["capabilities"]["ingestion"])
            bridge.workflow_vault = "different-vault"
            conn.request("GET", "/v1/status", headers={"Authorization": "Bearer " + token})
            self.assertIsNone(json.loads(conn.getresponse().read())["workflow"])
            conn.request("POST", "/v1/search", json.dumps({"vault_id": "test-vault",
                "group_id": "test-project", "query": "design", "limit": 10}),
                {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            facts = json.loads(response.read())["facts"]
            self.assertEqual(facts[0]["uuid"], "fixture-fact")
            self.assertEqual(facts[0]["invalid_at"], "2000-02-01T00:00:00Z")
            conn.request("POST", "/v1/search", json.dumps({"vault_id": "test-vault",
                "group_id": "test-project", "query": "design", "limit": 30, "active_only": True}),
                {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            payload = json.loads(response.read())
            self.assertEqual([fact["uuid"] for fact in payload["facts"]], ["active"])
            self.assertFalse(payload["candidate_limit_reached"])
            conn.request("POST", "/v1/search", json.dumps({"vault_id": "test-vault",
                "group_id": "test-project", "query": "archive", "limit": 30, "active_only": True}),
                {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {"facts": [], "candidate_limit_reached": True})
        finally:
            conn.close()
            for server in reversed(servers):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=5)
