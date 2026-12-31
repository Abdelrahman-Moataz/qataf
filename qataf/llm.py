"""Optional LLM layer (Gemini). Everything here fails soft: no key, no crash."""
from __future__ import annotations

import json
import os
import re

import httpx

MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


async def _ask(prompt: str, schema: dict | None = None, timeout: float = 45.0) -> dict | list | None:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.15, "responseMimeType": "application/json"},
    }
    if schema:
        body["generationConfig"]["responseSchema"] = schema
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                ENDPOINT.format(model=MODEL), params={"key": key}, json=body
            )
        if resp.status_code != 200:
            return None
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except Exception:
        return None


async def plan(query: str) -> dict:
    """Phrase -> better search queries + the fields worth collecting."""
    prompt = f"""You are planning a small public-data collection run.

The user asked for: {query!r}

Return JSON:
{{"queries": [3 web search queries that would surface pages listing this kind of data, in the language of the request and in English],
  "fields": [up to 8 short snake_case field names worth collecting per item, e.g. name, address, phone, rating, price]}}

Only public listing data. No private personal data."""
    schema = {
        "type": "OBJECT",
        "properties": {
            "queries": {"type": "ARRAY", "items": {"type": "STRING"}},
            "fields": {"type": "ARRAY", "items": {"type": "STRING"}},
        },
        "required": ["queries", "fields"],
    }
    out = await _ask(prompt, schema)
    if isinstance(out, dict):
        return {
            "queries": [str(q) for q in out.get("queries", [])][:3],
            "fields": [str(f) for f in out.get("fields", [])][:8],
        }
    return {"queries": [], "fields": []}


async def structure(text: str, query: str, fields: list[str] | None = None) -> list[dict]:
    """Messy page text -> rows. Used only when the deterministic extractors find nothing."""
    want = ", ".join(fields) if fields else "name, address, phone, rating, price, description"
    prompt = f"""From the page text below, pull a table of items matching: {query!r}.
Fields to fill where present: {want}.
Return JSON {{"rows": [{{...}}]}} with one object per distinct item, at most 60 rows.
Use empty strings for missing values. Do not invent values. Do not include private personal data.

PAGE TEXT:
{text[:9000]}"""
    schema = {
        "type": "OBJECT",
        "properties": {
            "rows": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {}, "additionalProperties": {"type": "STRING"}}}
        },
        "required": ["rows"],
    }
    out = await _ask(prompt, schema)
    rows = out.get("rows") if isinstance(out, dict) else None
    if not isinstance(rows, list):
        return []
    clean = []
    for row in rows[:60]:
        if not isinstance(row, dict):
            continue
        rec = {re.sub(r"\s+", "_", str(k)).strip("_").lower(): str(v).strip() for k, v in row.items() if str(v).strip()}
        if rec:
            clean.append(rec)
    return clean
