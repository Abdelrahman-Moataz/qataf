"""Run history in SQLite: what was asked, what came back, where the file is."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3

from . import paths

DB_PATH = os.path.join(paths.data_dir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "qataf.db")


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, query TEXT, fields TEXT, status TEXT, rows INTEGER,
            xlsx TEXT, error TEXT, log TEXT, sources TEXT, created_at TEXT
        )"""
    )
    return conn


def create(job_id: str, query: str, fields: list[str]) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO runs (id, query, fields, status, rows, xlsx, error, log, sources, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job_id, query, json.dumps(fields), "running", 0, "", "",
             json.dumps([]), json.dumps([]),
             dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )


def update(job_id: str, **kw) -> None:
    if not kw:
        return
    sets = ", ".join(f"{k}=?" for k in kw)
    with _conn() as conn:
        conn.execute(f"UPDATE runs SET {sets} WHERE id=?", (*kw.values(), job_id))


def get(job_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    for key in ("fields", "log", "sources"):
        try:
            d[key] = json.loads(d[key] or "[]")
        except Exception:
            d[key] = []
    return d


def recent(limit: int = 20) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d.pop("log", None)
        for key in ("fields", "sources"):
            try:
                d[key] = json.loads(d[key] or "[]")
            except Exception:
                d[key] = []
        out.append(d)
    return out
