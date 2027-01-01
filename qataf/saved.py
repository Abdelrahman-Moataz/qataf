"""Saved runs: the query, the cadence, the last result, and what changed since."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import uuid

from . import paths

CADENCES = {"hourly": 60, "daily": 60 * 24, "weekly": 60 * 24 * 7}
DEFAULT_CADENCE = "daily"


def _db_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(paths.data_dir(root), "qataf.db")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS saved (
            id TEXT PRIMARY KEY, query TEXT, cadence TEXT, fields TEXT, options TEXT,
            created_at TEXT, last_run TEXT, last_count INTEGER, snapshot TEXT)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS diffs (
            id TEXT PRIMARY KEY, saved_id TEXT, ran_at TEXT,
            added INTEGER, removed INTEGER, changed INTEGER, detail TEXT)"""
    )
    return conn


def _row_key(row: dict, index: int) -> str:
    for field in ("link", "url", "name", "title"):
        value = str(row.get(field) or "").strip()
        if value:
            return value
    return f"row-{index}"


def compare(previous: list[dict], current: list[dict]) -> dict:
    """What is new, what is gone, and which values moved."""
    before = {_row_key(r, i): r for i, r in enumerate(previous or [])}
    after = {_row_key(r, i): r for i, r in enumerate(current or [])}
    added = [after[k] for k in after if k not in before]
    removed = [before[k] for k in before if k not in after]
    changed: list[dict] = []
    for key in after:
        if key not in before:
            continue
        old, new = before[key], after[key]
        fields = set(old) | set(new)
        moved = []
        for field in sorted(fields):
            a = str(old.get(field) or "").strip()
            b = str(new.get(field) or "").strip()
            if a != b:
                moved.append({"field": field, "from": a, "to": b})
        if moved:
            changed.append({"key": key, "fields": moved})
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "counts": {"added": len(added), "removed": len(removed), "changed": len(changed),
                   "total": len(after), "previous": len(before)},
    }


def _load(row: sqlite3.Row) -> dict:
    out = dict(row)
    for key in ("fields", "options", "snapshot"):
        try:
            out[key] = json.loads(out[key] or "[]") if key != "options" else json.loads(out[key] or "{}")
        except Exception:
            out[key] = {} if key == "options" else []
    return out


def create(query: str, cadence: str = DEFAULT_CADENCE, fields=None, options: dict | None = None) -> dict:
    cadence = cadence if cadence in CADENCES else DEFAULT_CADENCE
    item = {
        "id": uuid.uuid4().hex[:12],
        "query": query.strip(),
        "cadence": cadence,
        "fields": json.dumps(fields or []),
        "options": json.dumps(options or {}),
        "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "last_run": "",
        "last_count": 0,
        "snapshot": "[]",
    }
    with _conn() as conn:
        conn.execute(
            "INSERT INTO saved (id, query, cadence, fields, options, created_at, last_run, last_count, snapshot)"
            " VALUES (:id,:query,:cadence,:fields,:options,:created_at,:last_run,:last_count,:snapshot)", item)
    return get(item["id"])  # type: ignore[return-value]


def update(saved_id: str, query: str | None = None, cadence: str | None = None) -> dict | None:
    sets, values = [], []
    if query is not None:
        sets.append("query=?")
        values.append(query.strip())
    if cadence is not None and cadence in CADENCES:
        sets.append("cadence=?")
        values.append(cadence)
    if not sets:
        return get(saved_id)
    with _conn() as conn:
        conn.execute(f"UPDATE saved SET {', '.join(sets)} WHERE id=?", (*values, saved_id))
    return get(saved_id)


def delete(saved_id: str) -> bool:
    with _conn() as conn:
        cur = conn.execute("DELETE FROM saved WHERE id=?", (saved_id,))
        conn.execute("DELETE FROM diffs WHERE saved_id=?", (saved_id,))
    return cur.rowcount > 0


def get(saved_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM saved WHERE id=?", (saved_id,)).fetchone()
    return _load(row) if row else None


def all_saved() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM saved ORDER BY created_at DESC").fetchall()
    out = []
    for row in rows:
        item = _load(row)
        item.pop("snapshot", None)
        item["due_in_minutes"] = _due_in(item)
        out.append(item)
    return out


def _due_in(item: dict) -> int:
    cadence = CADENCES.get(item.get("cadence") or DEFAULT_CADENCE, 1440)
    last = item.get("last_run") or item.get("created_at") or ""
    try:
        stamp = dt.datetime.strptime(last, "%Y-%m-%d %H:%M")
    except Exception:
        return 0
    next_at = stamp + dt.timedelta(minutes=cadence)
    return int((next_at - dt.datetime.now()).total_seconds() // 60)


def due_now() -> list[dict]:
    return [item for item in all_saved() if item["due_in_minutes"] <= 0]


def record_run(saved_id: str, rows: list[dict], columns: list[str] | None = None) -> dict:
    """Store this result and say what changed against the previous one."""
    item = get(saved_id)
    if not item:
        raise KeyError(saved_id)
    previous = item.get("snapshot") or []
    change = compare(previous, rows)
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with _conn() as conn:
        conn.execute(
            "UPDATE saved SET last_run=?, last_count=?, snapshot=? WHERE id=?",
            (stamp, len(rows), json.dumps(rows, ensure_ascii=False), saved_id))
        conn.execute(
            "INSERT INTO diffs (id, saved_id, ran_at, added, removed, changed, detail) VALUES (?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:12], saved_id, stamp, change["counts"]["added"],
             change["counts"]["removed"], change["counts"]["changed"],
             json.dumps({"added": change["added"][:200], "removed": change["removed"][:200],
                         "changed": change["changed"][:200], "counts": change["counts"]},
                        ensure_ascii=False)))
    change["ran_at"] = stamp
    change["first_run"] = not previous
    return change


def set_snapshot(saved_id: str, rows: list[dict], last_run: str = "") -> None:
    """Put back a result the browser kept, without pretending a run just happened."""
    with _conn() as conn:
        conn.execute("UPDATE saved SET snapshot=?, last_count=?, last_run=? WHERE id=?",
                     (json.dumps(rows, ensure_ascii=False), len(rows),
                      last_run or dt.datetime.now().strftime("%Y-%m-%d %H:%M"), saved_id))


def last_diff(saved_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM diffs WHERE saved_id=? ORDER BY ran_at DESC LIMIT 1", (saved_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    try:
        out["detail"] = json.loads(out.get("detail") or "{}")
    except Exception:
        out["detail"] = {}
    detail = out["detail"]
    out["added"] = detail.get("added", [])
    out["removed"] = detail.get("removed", [])
    out["changed"] = detail.get("changed", [])
    out["counts"] = {"added": len(out["added"]), "removed": len(out["removed"]),
                     "changed": len(out["changed"]),
                     "total": detail.get("counts", {}).get("total", 0),
                     "previous": detail.get("counts", {}).get("previous", 0)}
    return out
