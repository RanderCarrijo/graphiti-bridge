import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge.mcp import MCP, ProtocolError, decode_rpc
from bridge.projection import merge_managed
from bridge.server import BridgeServer
from bridge.state import Ledger


class LedgerTests(unittest.TestCase):
    def test_recovery_does_not_replay_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.sqlite"
            ledger = Ledger(path)
            args = ("vault", "project", "source", hashlib.sha256(b"test").hexdigest(), 0, "1")
            op = ledger.enqueue(*args)
            self.assertEqual(op, ledger.enqueue(*args))
            claimed = ledger.claim()
            self.assertEqual(claimed["state"], "processing")
            ledger.close()
            ledger = Ledger(path)
            try:
                ledger.recover()
                self.assertEqual(ledger.get(op)["state"], "unknown")
                self.assertIsNone(ledger.claim())
                with self.assertRaises(ValueError):
                    ledger.confirm(op, "wrong")
                ledger.confirm(op, claimed["episode_id"])
                self.assertEqual(ledger.get(op)["state"], "committed")
                self.assertEqual(op, ledger.enqueue(*args))
                self.assertIsNone(ledger.claim())
            finally:
                ledger.close()


class ProjectionTests(unittest.TestCase):
    def test_human_text_is_preserved(self):
        old = "---\r\ncustom: value\r\n---\r\n<!-- graphiti:start -->\r\nold\r\n<!-- graphiti:end -->\r\n## Human notes\r\nKeep me.\r\n"
        expected = old.replace("\r\nold\r\n", "\r\nnew\r\n")
        self.assertEqual(merge_managed(old, "new"), expected)
        self.assertEqual(merge_managed(expected, "new"), expected)
        for broken in ("unmanaged", old + "<!-- graphiti:start -->", "<!-- graphiti:end --><!-- graphiti:start -->"):
            with self.assertRaises(ValueError):
                merge_managed(broken, "new")


class MCPTests(unittest.TestCase):
    def test_protocol_and_endpoint(self):
        body = b'{"jsonrpc":"2.0","id":4,"result":{"facts":[]}}'
        self.assertEqual(decode_rpc(body, "application/json", 4), {"facts": []})
        self.assertEqual(decode_rpc(b"data: " + body + b"\r\n\r\n", "text/event-stream", 4), {"facts": []})
        with self.assertRaises(ProtocolError):
            decode_rpc(body, "application/json", 5)
        for url in ("http://example.com/mcp", "https://127.0.0.1/mcp", "http://127.0.0.1/mcp?q=x"):
            with self.assertRaises(ValueError):
                MCP(url)

    def test_scope_mismatch_is_rejected(self):
        client = MCP("http://127.0.0.1:8000/mcp/")
        with patch.object(client, "search_tool", return_value="group_ids"), patch.object(
            client, "rpc", return_value={"structuredContent": {"facts": [
                {"group_id": "other", "uuid": "x", "fact": "not authorized"}]}}):
            with self.assertRaises(ProtocolError):
                client.search("project", "query", 10)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.token = "a" * 48
        self.server = BridgeServer(0, self.token, "test-vault", ["project"], "http://127.0.0.1:8000/mcp/")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(method, path, body, headers or {})
            res = conn.getresponse()
            return res.status, json.loads(res.read())
        finally:
            conn.close()

    def test_requires_token_and_rejects_origin(self):
        self.assertEqual(self.request("GET", "/v1/status")[0], 401)
        self.assertEqual(self.request("GET", "/v1/status", headers={
            "Authorization": "Bearer " + self.token, "Origin": "https://example.invalid"})[0], 403)

    def test_scope_is_validated_before_upstream(self):
        status, _ = self.request("POST", "/v1/search", json.dumps({
            "vault_id": "test-vault", "group_id": "other", "query": "test", "limit": 10}),
            {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        self.assertEqual(status, 403)

    def test_status_never_claims_write_capabilities(self):
        with patch("bridge.server.MCP") as mock:
            mock.return_value.__enter__.return_value.search_tool.return_value = "group_ids"
            status, result = self.request("GET", "/v1/status", headers={"Authorization": "Bearer " + self.token})
        self.assertEqual(status, 200)
        self.assertEqual(result["capabilities"], {"search": True, "projection": False, "ingestion": False})


if __name__ == "__main__":
    unittest.main()
