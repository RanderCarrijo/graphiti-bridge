"""Durable operation ledger. A transport acknowledgement is never a commit."""

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager


class Ledger:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS operations (
            id TEXT PRIMARY KEY, vault_id TEXT NOT NULL, group_id TEXT NOT NULL,
            source_id TEXT NOT NULL, digest TEXT NOT NULL, chunk INTEGER NOT NULL,
            parser_version TEXT NOT NULL, episode_id TEXT NOT NULL UNIQUE,
            state TEXT NOT NULL CHECK(state IN ('queued','processing','unknown','committed','failed')),
            UNIQUE(vault_id,group_id,source_id,digest,chunk,parser_version)
        )""")

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def enqueue(self, vault_id, group_id, source_id, digest, chunk, parser_version):
        if (not all(isinstance(value, str) and value for value in (vault_id, group_id, source_id, parser_version))
                or not isinstance(digest, str) or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest) or type(chunk) is not int or chunk < 0):
            raise ValueError("Invalid operation key")
        key = json.dumps([vault_id, group_id, source_id, digest, chunk, parser_version], separators=(",", ":"))
        operation_id = hashlib.sha256(key.encode()).hexdigest()
        episode_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "graphiti-bridge:" + operation_id))
        with self.transaction():
            self.db.execute("INSERT OR IGNORE INTO operations VALUES (?,?,?,?,?,?,?,?,'queued')",
                            (operation_id, vault_id, group_id, source_id, digest, chunk, parser_version, episode_id))
        return operation_id

    def get(self, operation_id):
        row = self.db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
        return dict(row) if row else None

    def claim(self):
        with self.transaction():
            row = self.db.execute("SELECT * FROM operations WHERE state='queued' ORDER BY rowid LIMIT 1").fetchone()
            if row is None:
                return None
            self.db.execute("UPDATE operations SET state='processing' WHERE id=?", (row["id"],))
            return dict(row) | {"state": "processing"}

    def recover(self):
        # A crash can happen after the upstream commit but before the local update.
        # Unknown operations must be reconciled, not blindly submitted again.
        with self.transaction():
            self.db.execute("UPDATE operations SET state='unknown' WHERE state='processing'")

    def confirm(self, operation_id, persisted_episode_id):
        """Only call after an authoritative adapter verifies completed graph persistence."""
        with self.transaction():
            count = self.db.execute("""UPDATE operations SET state='committed'
                WHERE id=? AND episode_id=? AND state IN ('processing','unknown')""",
                                    (operation_id, persisted_episode_id)).rowcount
            if count != 1:
                raise ValueError("Operation state or persistence evidence mismatch")

    def mark_unknown(self, operation_id):
        with self.transaction():
            count = self.db.execute("UPDATE operations SET state='unknown' WHERE id=? AND state='processing'",
                                    (operation_id,)).rowcount
            if count != 1:
                raise ValueError("Operation is not processing")
