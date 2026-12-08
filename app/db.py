"""SQLite: схема, подключение, стартовые данные."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    login         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    title       TEXT NOT NULL,
    filename    TEXT NOT NULL,
    language    TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'queued',
    stage       TEXT NOT NULL DEFAULT '',
    progress    INTEGER NOT NULL DEFAULT 0,
    duration    REAL NOT NULL DEFAULT 0,
    size        INTEGER NOT NULL DEFAULT 0,
    transcript  TEXT NOT NULL DEFAULT '',
    segments    TEXT NOT NULL DEFAULT '[]',
    stt_billed  INTEGER NOT NULL DEFAULT 0,
    stt_cost    REAL NOT NULL DEFAULT 0,
    llm_cost    REAL NOT NULL DEFAULT 0,
    engine      TEXT NOT NULL DEFAULT 'yandex',
    error       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS ai_runs (
    id         TEXT PRIMARY KEY,
    job_id     TEXT NOT NULL,
    action     TEXT NOT NULL,
    prompt     TEXT NOT NULL DEFAULT '',
    result     TEXT NOT NULL DEFAULT '',
    error      TEXT NOT NULL DEFAULT '',
    model      TEXT NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd   REAL NOT NULL DEFAULT 0,
    cost_rub   REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_ai_job ON ai_runs(job_id, created_at DESC);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def connect() -> sqlite3.Connection:
    Config.ensure_dirs()
    conn = sqlite3.connect(str(Config.DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    with get_db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = ()) -> dict | None:
    with get_db() as conn:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None


def execute(sql: str, params: tuple = ()) -> int:
    with get_db() as conn:
        cur = conn.execute(sql, params)
        return int(cur.lastrowid or 0)


def _ensure_column(conn, table: str, column: str, ddl: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    Config.ensure_dirs()
    with get_db() as conn:
        conn.executescript(SCHEMA)
        _ensure_column(conn, "jobs", "stt_billed", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "jobs", "stt_cost", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "jobs", "llm_cost", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "jobs", "engine", "TEXT NOT NULL DEFAULT 'yandex'")
        _ensure_column(conn, "ai_runs", "prompt_tokens", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "ai_runs", "completion_tokens", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "ai_runs", "cached_tokens", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "ai_runs", "cost_usd", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "ai_runs", "cost_rub", "REAL NOT NULL DEFAULT 0")

    from .security import hash_password
    from .settings_store import seed_settings

    seed_settings()

    row = query_one("SELECT COUNT(*) AS n FROM users")
    if row and row["n"] == 0:
        execute(
            "INSERT INTO users (login, password_hash, role, created_at) VALUES (?, ?, 'admin', ?)",
            (Config.ADMIN_LOGIN, hash_password(Config.ADMIN_PASSWORD), utcnow()),
        )

    from . import offline
    from .settings_store import get_setting, set_setting
    # Встроенная Tiny должна работать сразу — в том числе при обновлении поверх
    # старой папки data. Делаем это один раз и только если нет ключа Yandex.
    if (offline.model_ready("tiny") and not get_setting("yandex_api_key")
            and not get_setting("tiny_autoswitch_done")):
        others = [name for name in offline.installed_models() if name != "tiny"]
        if not others:
            set_setting("stt_provider", "local")
            set_setting("local_model", "tiny")
        set_setting("tiny_autoswitch_done", "1")
