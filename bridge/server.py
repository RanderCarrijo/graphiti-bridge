"""Authenticated local read-only bridge. No vault writes are enabled."""

import argparse
import getpass
import hmac
import http.client
import json
import os
import re
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .mcp import MCP, ProtocolError, parse_json

MAX_REQUEST = 8192
ACTIVE_SEARCH_CANDIDATES = 100
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
ID_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")


class BridgeServer(HTTPServer):
    allow_reuse_address = False

    def __init__(self, port, token, vault_id, groups, endpoint, workflow_vault=None):
        if not TOKEN_PATTERN.fullmatch(token) or not ID_PATTERN.fullmatch(vault_id):
            raise ValueError("Invalid token or vault identifier")
        if not groups or any(not ID_PATTERN.fullmatch(group) for group in groups):
            raise ValueError("At least one valid group is required")
        MCP(endpoint)  # Validate before accepting requests.
        self.token = token
        self.vault_id = vault_id
        self.groups = tuple(sorted(set(groups)))
        self.endpoint = endpoint
        self.workflow_vault = workflow_vault
        super().__init__(("127.0.0.1", port), Handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(10)
        return sock, addr


class Handler(BaseHTTPRequestHandler):
    server_version = "GraphitiBridge"
    sys_version = ""

    def log_message(self, *_):
        # Request paths, credentials and document content are not logged.
        return

    def respond(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        if self.headers.get_all("Host") != [host] or self.headers.get("Origin") is not None:
            self.respond(403, {"error": "Forbidden origin"})
            return False
        values = self.headers.get_all("Authorization")
        if (not values or len(values) != 1 or not values[0].isascii() or
                not hmac.compare_digest(values[0], "Bearer " + self.server.token)):
            self.respond(401, {"error": "Unauthorized"})
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path != "/v1/status":
            self.respond(404, {"error": "Not found"})
            return
        available = False
        client = MCP(self.server.endpoint)
        try:
            with client:
                client.search_tool()
                available = True
        except (OSError, http.client.HTTPException, ProtocolError, ValueError):
            pass
        status = {
            "version": 1,
            "vault_id": self.server.vault_id,
            "groups": self.server.groups,
            "capabilities": {"search": available, "projection": False, "ingestion": False},
        }
        if getattr(self.server, "workflow_vault", None) is not None:
            status["workflow"] = client.workflow_health(self.server.workflow_vault)
        self.respond(200, status)

    def do_POST(self):
        if not self.authorized():
            return
        if self.path != "/v1/search":
            self.respond(404, {"error": "Not found"})
            return
        try:
            lengths = self.headers.get_all("Content-Length")
            if not lengths or len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                raise ValueError
            length = int(lengths[0])
            if not 0 < length <= MAX_REQUEST or self.headers.get_content_type() != "application/json":
                raise ValueError
            data = parse_json(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            if data.get("vault_id") != self.server.vault_id or data.get("group_id") not in self.server.groups:
                self.respond(403, {"error": "Scope not authorized"})
                return
            query = data.get("query")
            limit = data.get("limit")
            active_only = data.get("active_only", False)
            if (not isinstance(query, str) or not 1 <= len(query.strip()) <= 500
                    or type(limit) is not int or not 1 <= limit <= 30 or type(active_only) is not bool):
                raise ValueError
        except (ValueError, TypeError, UnicodeError, OSError, ProtocolError):
            self.respond(400, {"error": "Invalid request"})
            return
        candidate_limit = ACTIVE_SEARCH_CANDIDATES if active_only else limit
        try:
            with MCP(self.server.endpoint) as client:
                facts = client.search(data["group_id"], query.strip(), candidate_limit)
        except (OSError, http.client.HTTPException, ProtocolError, ValueError):
            self.respond(502, {"error": "Upstream search unavailable"})
            return
        if not active_only:
            self.respond(200, {"facts": facts})
            return
        now = datetime.now(UTC)
        active = [
            fact for fact in facts
            if (fact["valid_at"] is None or datetime.fromisoformat(fact["valid_at"]) <= now)
            and all(fact[key] is None or datetime.fromisoformat(fact[key]) > now
                    for key in ("invalid_at", "expired_at"))
        ]
        self.respond(200, {"facts": active[:limit],
                           "candidate_limit_reached": len(active) < limit and len(facts) == candidate_limit})


def main():
    parser = argparse.ArgumentParser(description="Graphiti Bridge local service")
    parser.add_argument("--port", type=int, default=18180)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000/mcp")
    parser.add_argument("--vault-id", required=True)
    parser.add_argument("--group", action="append", required=True)
    parser.add_argument("--workflow-vault", type=Path, help="Show health only for the specified upstream vault")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be between 1024 and 65535")
    workflow_vault = None
    if args.workflow_vault is not None:
        try:
            vault = args.workflow_vault.expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            parser.error("The workflow vault path is unavailable")
        if not vault.is_dir():
            parser.error("The workflow vault must be a directory")
        workflow_vault = str(vault)
    token = os.environ.get("GRAPHITI_BRIDGE_TOKEN") or getpass.getpass("Bridge token: ")
    with BridgeServer(args.port, token, args.vault_id, args.group, args.endpoint, workflow_vault) as server:
        print("Graphiti Bridge listening on loopback. Read-only mode.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
