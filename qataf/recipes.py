"""A recipe: the fields he marked by hand on one site, used exactly on later runs."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import urllib.parse
import uuid

from . import paths


def _db_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(paths.data_dir(root), "qataf.db")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS recipes (
            id TEXT PRIMARY KEY, domain TEXT, name TEXT, fields TEXT,
            created_at TEXT, last_used TEXT, runs INTEGER)"""
    )
    return conn


def domain_of(url: str) -> str:
    try:
        host = urllib.parse.urlsplit(url if "//" in url else "https://" + url).netloc.lower()
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def _load(row: sqlite3.Row) -> dict:
    out = dict(row)
    try:
        out["fields"] = json.loads(out.get("fields") or "{}")
    except Exception:
        out["fields"] = {}
    return out


def save(domain: str, name: str, fields: dict) -> dict:
    domain = domain_of(domain) or domain.strip().lower()
    item = {
        "id": uuid.uuid4().hex[:12],
        "domain": domain,
        "name": (name or domain)[:60],
        "fields": json.dumps(fields, ensure_ascii=False),
        "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "last_used": "",
        "runs": 0,
    }
    with _conn() as conn:
        conn.execute("DELETE FROM recipes WHERE domain=?", (domain,))
        conn.execute(
            "INSERT INTO recipes (id, domain, name, fields, created_at, last_used, runs)"
            " VALUES (:id,:domain,:name,:fields,:created_at,:last_used,:runs)", item)
    return get(item["id"])  # type: ignore[return-value]


def get(recipe_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM recipes WHERE id=?", (recipe_id,)).fetchone()
    return _load(row) if row else None


def for_domain(url_or_domain: str) -> dict | None:
    domain = domain_of(url_or_domain) or url_or_domain.strip().lower()
    with _conn() as conn:
        row = conn.execute("SELECT * FROM recipes WHERE domain=?", (domain,)).fetchone()
    return _load(row) if row else None


def all_recipes() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM recipes ORDER BY created_at DESC").fetchall()
    return [_load(r) for r in rows]


def update(recipe_id: str, name: str | None = None, fields: dict | None = None) -> dict | None:
    sets, values = [], []
    if name:
        sets.append("name=?")
        values.append(name[:60])
    if fields:
        sets.append("fields=?")
        values.append(json.dumps(fields, ensure_ascii=False))
    if sets:
        with _conn() as conn:
            conn.execute(f"UPDATE recipes SET {', '.join(sets)} WHERE id=?", (*values, recipe_id))
    return get(recipe_id)


def touch(recipe_id: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE recipes SET last_used=?, runs=runs+1 WHERE id=?",
                     (dt.datetime.now().strftime("%Y-%m-%d %H:%M"), recipe_id))


def delete(recipe_id: str) -> bool:
    with _conn() as conn:
        cur = conn.execute("DELETE FROM recipes WHERE id=?", (recipe_id,))
    return cur.rowcount > 0
