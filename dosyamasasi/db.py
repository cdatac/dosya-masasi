"""Veritabanı katmanı: tek kullanıcıda SQLite, ekipte ortak PostgreSQL.

SQL taşınabilir yazıldı; '?' yer tutucuları PostgreSQL için '%s'e çevrilir.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS matters (
  id {pk},
  code TEXT UNIQUE,
  title TEXT NOT NULL,
  client TEXT DEFAULT '',
  matter_type TEXT DEFAULT 'diger',
  stage TEXT DEFAULT '',
  status TEXT DEFAULT 'acik',
  responsible TEXT DEFAULT '',
  kurum_no TEXT DEFAULT '',
  opened_at TEXT,
  closed_at TEXT,
  last_activity TEXT,
  created_by TEXT DEFAULT 'user',
  verified INTEGER DEFAULT 1,
  keywords TEXT DEFAULT '',
  notes TEXT DEFAULT '',
  ai_blocked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ai_log (
  id {pk},
  at TEXT,
  provider TEXT,
  local INTEGER DEFAULT 0,
  tier TEXT,
  task TEXT,
  matter_id INTEGER,
  chars_in INTEGER,
  chars_out INTEGER,
  masked INTEGER DEFAULT 0,
  ok INTEGER DEFAULT 1,
  error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS parties (
  id {pk},
  matter_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  role TEXT DEFAULT '',
  aliases TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS emails (
  id {pk},
  message_id TEXT UNIQUE,
  graph_id TEXT,
  conversation_id TEXT,
  thread_key TEXT,
  in_reply_to TEXT,
  refs TEXT,
  norm_subject TEXT,
  subject TEXT,
  from_addr TEXT,
  from_name TEXT,
  to_addrs TEXT,
  cc_addrs TEXT,
  sent_at TEXT,
  body_text TEXT,
  clean_text TEXT,
  summary TEXT DEFAULT '',
  email_type TEXT DEFAULT '',
  important INTEGER DEFAULT 0,
  bulk INTEGER DEFAULT 0,
  matter_id INTEGER,
  link_method TEXT DEFAULT '',
  confidence REAL,
  routed INTEGER DEFAULT 0,
  source TEXT,
  origin TEXT,
  content_hash TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_emails_thread ON emails(thread_key);
CREATE INDEX IF NOT EXISTS ix_emails_conv ON emails(conversation_id);
CREATE INDEX IF NOT EXISTS ix_emails_matter ON emails(matter_id);
CREATE INDEX IF NOT EXISTS ix_emails_hash ON emails(content_hash);
CREATE TABLE IF NOT EXISTS attachments (
  id {pk},
  email_id INTEGER NOT NULL,
  filename TEXT,
  content_type TEXT,
  size INTEGER,
  path TEXT,
  text TEXT
);
CREATE TABLE IF NOT EXISTS deadlines (
  id {pk},
  matter_id INTEGER,
  email_id INTEGER,
  title TEXT NOT NULL,
  due_date TEXT NOT NULL,
  kind TEXT DEFAULT 'firm',
  status TEXT DEFAULT 'oneri',
  basis TEXT DEFAULT '',
  rule TEXT DEFAULT '',
  warning TEXT DEFAULT '',
  confidence REAL,
  outlook_event_id TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS suggestions (
  id {pk},
  kind TEXT NOT NULL,
  email_id INTEGER,
  matter_id INTEGER,
  payload TEXT,
  confidence REAL,
  reason TEXT DEFAULT '',
  status TEXT DEFAULT 'pending',
  resolution TEXT,
  created_at TEXT,
  resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS extractions (
  id {pk},
  matter_id INTEGER UNIQUE,
  schema_name TEXT,
  data TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hints (
  id {pk},
  matter_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_profiles (
  id {pk},
  name TEXT NOT NULL,
  matter_id INTEGER,
  description TEXT DEFAULT '',
  folders TEXT DEFAULT '[]',
  include_subfolders INTEGER DEFAULT 1,
  email_domains TEXT DEFAULT '[]',
  emails TEXT DEFAULT '[]',
  keywords TEXT DEFAULT '[]',
  match_mode TEXT DEFAULT 'all',
  days_back INTEGER DEFAULT 180,
  include_attachments INTEGER DEFAULT 1,
  enabled INTEGER DEFAULT 1,
  role TEXT DEFAULT 'dosya',
  export_name TEXT DEFAULT '',
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS kv (
  k TEXT PRIMARY KEY,
  v TEXT
);
"""


MIGRATIONS = [("matters", "ai_blocked", "INTEGER DEFAULT 0")]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, url: str = "", data_dir: Path | None = None):
        self.lock = threading.RLock()
        self.is_pg = url.startswith("postgres")
        if self.is_pg:
            try:
                import psycopg  # type: ignore
            except ImportError as e:  # pragma: no cover
                raise RuntimeError("PostgreSQL için 'pip install psycopg[binary]' gerekli") from e
            self.conn = psycopg.connect(url, autocommit=True)
            schema = SCHEMA.replace("{pk}", "BIGSERIAL PRIMARY KEY")
        else:
            path = url[len("sqlite:///"):] if url.startswith("sqlite:///") else str((data_dir or Path(".")) / "dosyamasasi.db")
            self.conn = sqlite3.connect(path, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            schema = SCHEMA.replace("{pk}", "INTEGER PRIMARY KEY AUTOINCREMENT")
        with self.lock:
            for stmt in [s.strip() for s in schema.split(";") if s.strip()]:
                self._raw(stmt)
            for table, col, ddl in MIGRATIONS:          # eski veritabanlarına sonradan eklenen sütunlar
                try:
                    self._raw(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
                except Exception:
                    pass                                 # sütun zaten var

    # -- düşük seviye -------------------------------------------------
    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.is_pg else sql

    def _raw(self, sql: str, params: Iterable[Any] = ()):
        cur = self.conn.cursor()
        cur.execute(self._sql(sql), tuple(params))
        if not self.is_pg:
            self.conn.commit()
        return cur

    def _rows(self, cur) -> list[dict]:
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    # -- genel API ------------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.lock:
            return self._raw(sql, params).rowcount

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            return self._rows(self._raw(sql, params))

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, data: dict) -> int:
        cols = list(data.keys())
        ph = ",".join("?" for _ in cols)
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({ph})"
        with self.lock:
            if self.is_pg:
                cur = self._raw(sql + " RETURNING id", data.values())
                return cur.fetchone()[0]
            return self._raw(sql, data.values()).lastrowid

    def update(self, table: str, row_id: int, data: dict) -> None:
        if not data:
            return
        sets = ",".join(f"{k}=?" for k in data)
        self.execute(f"UPDATE {table} SET {sets} WHERE id=?", [*data.values(), row_id])

    def kv_get(self, key: str, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", [key])
        return json.loads(r["v"]) if r else default

    def kv_set(self, key: str, value) -> None:
        v = json.dumps(value, ensure_ascii=False)
        with self.lock:
            if self.execute("UPDATE kv SET v=? WHERE k=?", [v, key]) == 0:
                self.execute("INSERT INTO kv (k, v) VALUES (?, ?)", [key, v])
