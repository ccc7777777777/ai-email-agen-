from __future__ import annotations

import json
import os
import platform
import sqlite3
import threading
from functools import wraps
from pathlib import Path
from typing import Any


def _locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return wrapped


def data_directory() -> Path:
    if platform.system() == "Windows":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif platform.system() == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = root / "LocalEmailAssistant"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Store:
    def __init__(self, path: str | Path | None = None):
        self.lock = threading.RLock()
        self.path = Path(path) if path else data_directory() / "mail.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if os.name != "nt":
            os.chmod(self.path.parent, 0o700)
            if self.path.exists():
                os.chmod(self.path, 0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._schema()

    def _schema(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, email TEXT NOT NULL,
                token_key TEXT NOT NULL, expires_at REAL NOT NULL DEFAULT 0,
                sync_cursor TEXT NOT NULL DEFAULT '', last_sync REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT NOT NULL, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                thread_id TEXT NOT NULL DEFAULT '', sender TEXT NOT NULL DEFAULT '',
                to_line TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '', received_at TEXT NOT NULL DEFAULT '',
                unread INTEGER NOT NULL DEFAULT 0, important INTEGER NOT NULL DEFAULT 0,
                labels TEXT NOT NULL DEFAULT '[]', etag TEXT NOT NULL DEFAULT '',
                message_id_header TEXT NOT NULL DEFAULT '',
                references_header TEXT NOT NULL DEFAULT '',
                analysis TEXT NOT NULL DEFAULT '', analysis_key TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(account_id, id)
            );
            CREATE INDEX IF NOT EXISTS messages_date ON messages(account_id, received_at DESC);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                estimated_tokens INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
            );
            """
        )
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(messages)")}
        if "message_id_header" not in columns:
            self.db.execute(
                "ALTER TABLE messages ADD COLUMN message_id_header TEXT NOT NULL DEFAULT ''"
            )
        if "references_header" not in columns:
            self.db.execute(
                "ALTER TABLE messages ADD COLUMN references_header TEXT NOT NULL DEFAULT ''"
            )
        self.db.commit()

    @_locked
    def account_list(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.db.execute(
            "SELECT id, provider, email, last_sync FROM accounts ORDER BY email"
        )]

    @_locked
    def add_account(self, account_id: str, provider: str, email: str, token_key: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO accounts(id,provider,email,token_key) VALUES(?,?,?,?)",
            (account_id, provider, email, token_key),
        )
        self.db.commit()

    @_locked
    def get_account(self, account_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        return dict(row) if row else None

    @_locked
    def remove_account(self, account_id: str) -> None:
        self.db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        self.db.commit()

    @_locked
    def save_cursor(self, account_id: str, cursor: str, synced_at: float) -> None:
        self.db.execute("UPDATE accounts SET sync_cursor=?,last_sync=? WHERE id=?",
                        (cursor, synced_at, account_id))
        self.db.commit()

    @_locked
    def upsert_messages(self, account_id: str, messages: list[dict[str, Any]]) -> None:
        self.db.executemany(
            """INSERT INTO messages(id,account_id,thread_id,sender,to_line,subject,body,
               received_at,unread,important,labels,etag,message_id_header,references_header) VALUES(
               :id,:account_id,:thread_id,:sender,:to_line,:subject,:body,:received_at,
               :unread,:important,:labels,:etag,:message_id_header,:references_header)
               ON CONFLICT(account_id,id) DO UPDATE SET
               thread_id=excluded.thread_id,sender=excluded.sender,to_line=excluded.to_line,
               subject=excluded.subject,body=excluded.body,received_at=excluded.received_at,
               unread=excluded.unread,important=excluded.important,labels=excluded.labels,
               etag=excluded.etag,message_id_header=excluded.message_id_header,
               references_header=excluded.references_header
               WHERE messages.etag != excluded.etag OR messages.unread != excluded.unread
               OR messages.important != excluded.important OR messages.labels != excluded.labels""",
            [{**m, "account_id": account_id, "labels": json.dumps(m.get("labels", [])),
              "message_id_header": m.get("message_id_header", ""),
              "references_header": m.get("references_header", "")}
             for m in messages],
        )
        self.db.commit()

    @_locked
    def delete_message(self, account_id: str, message_id: str) -> None:
        self.db.execute("DELETE FROM messages WHERE account_id=? AND id=?", (account_id, message_id))
        self.db.commit()

    @_locked
    def get_messages(self, account_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        query = """SELECT m.*,a.email AS account_email,a.provider AS provider FROM messages m
                   JOIN accounts a ON a.id=m.account_id"""
        params: list[Any] = []
        if account_id:
            query += " WHERE account_id=?"
            params.append(account_id)
        query += " ORDER BY received_at DESC LIMIT ?"
        params.append(limit)
        results = []
        for row in self.db.execute(query, params):
            item = dict(row)
            item["labels"] = json.loads(item["labels"])
            item["analysis"] = json.loads(item["analysis"]) if item["analysis"] else None
            results.append(item)
        return results

    @_locked
    def get_message(self, account_id: str, message_id: str) -> dict[str, Any] | None:
        rows = self.db.execute(
            "SELECT * FROM messages WHERE account_id=? AND id=?", (account_id, message_id)
        ).fetchone()
        if not rows:
            return None
        item = dict(rows)
        item["labels"] = json.loads(item["labels"])
        item["analysis"] = json.loads(item["analysis"]) if item["analysis"] else None
        return item

    @_locked
    def set_analysis(self, account_id: str, message_id: str, data: dict[str, Any],
                     analysis_key: str) -> None:
        self.db.execute(
            "UPDATE messages SET analysis=?,analysis_key=? WHERE account_id=? AND id=?",
            (json.dumps(data), analysis_key, account_id, message_id),
        )
        self.db.commit()

    @_locked
    def record_ai_call(self, kind: str, estimated_tokens: int) -> None:
        import time
        self.db.execute("INSERT INTO metrics(kind,estimated_tokens,created_at) VALUES(?,?,?)",
                        (kind, estimated_tokens, time.time()))
        self.db.commit()

    @_locked
    def metrics(self) -> dict[str, int]:
        row = self.db.execute(
            "SELECT COUNT(*) AS calls,COALESCE(SUM(estimated_tokens),0) AS tokens FROM metrics"
        ).fetchone()
        return dict(row)

    @_locked
    def close(self) -> None:
        self.db.close()
