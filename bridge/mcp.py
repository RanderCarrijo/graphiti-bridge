"""Bounded, loopback-only MCP adapter for the session-based protocol."""

import http.client
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

PROTOCOL = "2025-11-25"
MAX_RESPONSE = 1024 * 1024


class ProtocolError(Exception):
    pass


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON field")
        obj[key] = value
    return obj


def _invalid_constant(_):
    raise ValueError("Non-finite JSON constant")


def parse_json(data):
    try:
        return json.loads(data, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError, TypeError) as exc:
        raise ProtocolError("Invalid JSON") from exc


def validate_timestamp(value):
    if value is None:
        return
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value
    ):
        raise ProtocolError("Invalid temporal metadata")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ProtocolError("Invalid temporal metadata") from exc


def decode_rpc(data, content_type, rpc_id):
    try:
        text = data.decode("utf-8")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type == "text/event-stream":
            messages = []
            for block in text.replace("\r\n", "\n").split("\n\n"):
                lines = [line[5:].lstrip() for line in block.splitlines() if line.startswith("data:")]
                if lines:
                    messages.append(parse_json("\n".join(lines)))
        elif media_type == "application/json":
            messages = [parse_json(text)]
        else:
            raise ProtocolError("Unexpected MCP response type")
        matches = [m for m in messages if isinstance(m, dict) and m.get("jsonrpc") == "2.0"
                   and type(m.get("id")) is int and m.get("id") == rpc_id]
        if len(matches) != 1 or "error" in matches[0] or not isinstance(matches[0].get("result"), dict):
            raise ProtocolError("MCP request failed")
        return matches[0]["result"]
    except (ValueError, UnicodeError) as exc:
        raise ProtocolError("Invalid MCP response") from exc


class MCP:
    def __init__(self, endpoint):
        url = urlsplit(endpoint)
        if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or url.password
                or url.query or url.fragment or url.path not in ("/mcp", "/mcp/")):
            raise ValueError("Use a loopback HTTP MCP endpoint with /mcp or /mcp/.")
        self.port = url.port or 80
        self.path = url.path
        self.session = None
        self.next_id = 0

    def workflow_health(self, vault_dir):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            connection.request("GET", "/health", headers={"Accept": "application/json"})
            response = connection.getresponse()
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if response.status not in (200, 503) or content_type != "application/json":
                return None
            body = response.read(16_385)
            if len(body) > 16_384:
                return None
            health = parse_json(body)
        except (OSError, http.client.HTTPException, ProtocolError):
            return None
        finally:
            connection.close()

        if not isinstance(health, dict) or health.get("service") != "graphiti-mcp":
            return None
        database = health.get("database")
        projection = health.get("obsidian_sync")
        ingestion = health.get("obsidian_raw_watcher")
        if not all(isinstance(section, dict) for section in (database, projection, ingestion)):
            return None
        advertised_vault = projection.get("vault_path")
        if not isinstance(advertised_vault, str) or not Path(advertised_vault).is_absolute():
            return None
        try:
            actual = Path(advertised_vault).resolve(strict=True)
            expected = Path(vault_dir).resolve(strict=True)
            if not expected.is_dir() or os.path.normcase(str(actual)) != os.path.normcase(str(expected)):
                return None
        except (OSError, ValueError, RuntimeError):
            return None
        flags = (database.get("ok"), projection.get("enabled"), projection.get("vault_writable"),
                 ingestion.get("enabled"), ingestion.get("running"), ingestion.get("raw_dir_exists"))
        if any(type(value) is not bool for value in flags):
            return None
        db_ok, sync_enabled, vault_writable, raw_enabled, raw_running, raw_dir_exists = flags
        db_ok = db_ok and response.status == 200
        return {
            "database": "healthy" if db_ok else "unavailable",
            "projection": "disabled" if not sync_enabled else "enabled" if db_ok and vault_writable else "unavailable",
            "ingestion": "disabled" if not raw_enabled else "running" if db_ok and raw_running and raw_dir_exists else "unavailable",
        }

    def _request(self, method, body=None, initialized=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=12)
        headers = {"Accept": "application/json, text/event-stream"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if initialized:
            headers["MCP-Protocol-Version"] = PROTOCOL
            if self.session:
                headers["Mcp-Session-Id"] = self.session
        try:
            conn.request(method, self.path, None if body is None else json.dumps(body), headers)
            res = conn.getresponse()
            # Never follow redirects or pass credentials to another host.
            if res.status not in (200, 202, 204):
                raise ProtocolError("MCP HTTP request failed")
            data = res.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise ProtocolError("MCP response exceeds limit")
            return res.status, res.headers, data
        finally:
            conn.close()

    def __enter__(self):
        try:
            status, headers, data = self._request("POST", {
                "jsonrpc": "2.0", "id": 0, "method": "initialize",
                "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                           "clientInfo": {"name": "Graphiti Bridge", "version": "2.0.0-beta.2"}}})
            session = headers.get("Mcp-Session-Id")
            if session is not None and not re.fullmatch(r"[\x21-\x7e]{1,1024}", session):
                raise ProtocolError("Invalid MCP session identifier")
            self.session = session
            reply = decode_rpc(data, headers.get("Content-Type", ""), 0)
            if status != 200 or reply.get("protocolVersion") != PROTOCOL:
                raise ProtocolError("Unsupported MCP protocol version")
            status, _, _ = self._request("POST", {"jsonrpc": "2.0", "method": "notifications/initialized"},
                                         initialized=True)
            if status not in (202, 204):
                raise ProtocolError("MCP initialization failed")
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        if self.session:
            try:
                self._request("DELETE", initialized=True)
            except (OSError, http.client.HTTPException, ProtocolError):
                pass
            finally:
                self.session = None

    def rpc(self, method, params):
        self.next_id += 1
        status, headers, data = self._request("POST", {"jsonrpc": "2.0", "id": self.next_id,
                                                        "method": method, "params": params}, initialized=True)
        if status != 200:
            raise ProtocolError("MCP reply missing")
        return decode_rpc(data, headers.get("Content-Type", ""), self.next_id)

    def search_tool(self):
        cursor = None
        seen = set()
        for _ in range(10):
            reply = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools = reply.get("tools")
            if not isinstance(tools, list) or any(not isinstance(tool, dict) for tool in tools):
                raise ProtocolError("Invalid tool list")
            for tool in tools:
                if isinstance(tool, dict) and tool.get("name") == "search_memory_facts":
                    schema = tool.get("inputSchema", {})
                    props = schema.get("properties") if isinstance(schema, dict) else None
                    if not isinstance(props, dict):
                        raise ProtocolError("Invalid search tool schema")
                    if "group_ids" in props:
                        return "group_ids"
                    if "group_id" in props:
                        return "group_id"
                    raise ProtocolError("Upstream does not support explicit group scope")
            cursor = reply.get("nextCursor")
            if cursor is None:
                break
            if not isinstance(cursor, str) or not cursor or len(cursor) > 4096 or cursor in seen:
                raise ProtocolError("Invalid search pagination cursor")
            seen.add(cursor)
        raise ProtocolError("Search tool unavailable")

    def search(self, group, query, limit):
        scope = self.search_tool()
        result = self.rpc("tools/call", {"name": "search_memory_facts", "arguments": {
            scope: [group] if scope == "group_ids" else group, "query": query, "max_facts": limit}})
        if type(result.get("isError", False)) is not bool or result.get("isError"):
            raise ProtocolError("Search failed")
        payload = result.get("structuredContent")
        if payload is None:
            content = result.get("content", [])
            if not isinstance(content, list) or any(not isinstance(item, dict) for item in content):
                raise ProtocolError("Invalid search content")
            texts = [item.get("text") for item in content if item.get("type") == "text"]
            if len(texts) != 1 or not isinstance(texts[0], str):
                raise ProtocolError("Unsupported search result")
            payload = parse_json(texts[0])
        if not isinstance(payload, dict):
            raise ProtocolError("Invalid search payload")
        payload = payload.get("result", payload)
        if not isinstance(payload, dict) or payload.get("error") or not isinstance(payload.get("facts"), list):
            raise ProtocolError("Search failed")
        facts = []
        for fact in payload["facts"]:
            if (not isinstance(fact, dict) or fact.get("group_id") != group
                    or not isinstance(fact.get("fact"), str) or not fact["fact"].strip()
                    or not isinstance(fact.get("uuid"), str) or not fact["uuid"].strip()):
                raise ProtocolError("Unexpected fact scope or format")
            for key in ("valid_at", "invalid_at", "expired_at"):
                validate_timestamp(fact.get(key))
            facts.append({key: fact.get(key) for key in
                          ("uuid", "fact", "group_id", "valid_at", "invalid_at", "expired_at")})
        return facts[:limit]
