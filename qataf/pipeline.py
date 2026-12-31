"""The run: input -> pages -> rows -> Excel."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
import urllib.parse

from . import discover, export, llm
from . import fetch
from .extract import dedupe, extract, order_columns
from .fetch import Fetcher


async def run(query: str, fields: list[str] | None = None, max_pages: int = 5,
              use_llm: bool = True, render_js: bool = True, log=None) -> dict:
    def say(msg: str) -> None:
        if log:
            log(msg)

    started = time.time()
    rows: list[dict] = []
    sources: list[str] = []
    strategies: dict[str, int] = {}
    fetcher = Fetcher()

    try:
        lines = [ln.strip() for ln in query.splitlines() if ln.strip()]
        urls = [ln for ln in lines if discover.looks_like_url(ln)]
        if lines and len(urls) == len(lines):
            seeds = [{"url": discover.normalize_url(u), "title": ""} for u in urls[:max(1, max_pages)]]
            say(f"{len(seeds)} لينك:")
            for s_ in seeds:
                say("  " + s_["url"])
        else:
            queries = [query]
            if use_llm and llm.available():
                plan = await llm.plan(query)
                if plan.get("queries"):
                    queries = plan["queries"][:2]
                    say("خططت البحث: " + " | ".join(queries))
                if plan.get("fields") and not fields:
                    fields = plan["fields"]
                    say("الأعمدة المقترحة: " + ", ".join(fields))
            seeds = []
            for q in queries:
                say(f"بدوّر: {q}")
                found = await discover.search(fetcher, q, limit=max(2, max_pages // len(queries) + 1))
                if not found:
                    say("  مفيش نتايج بحث، هحاول أفتح الصفحة كأنها لينك")
                seeds.extend(found)
                if len(seeds) >= max_pages:
                    break
            seen_hosts = set()
            trimmed = []
            for s in seeds:
                host = urllib.parse.urlsplit(s["url"]).netloc
                if host in seen_hosts:
                    continue
                seen_hosts.add(host)
                trimmed.append(s)
            seeds = trimmed[:max_pages]
            say(f"هفتح {len(seeds)} صفحة")

        for seed in seeds:
            url = seed["url"]
            say(f"→ {url}")
            got = await fetcher.get(url)
            if got["error"]:
                say(f"  فشل: {got['error']}")
                continue
            sources.append(got["url"])
            page = extract(got["html"], got["url"])
            if len(page["rows"]) < 3 and render_js:
                say("  الصفحة بتبني نفسها بـJavaScript، هفتحها في Chrome")
                dom = fetch.render(got["url"])
                if dom:
                    rendered = extract(dom, got["url"])
                    if len(rendered["rows"]) > len(page["rows"]):
                        page = rendered
                        page["strategy"] = "cards (js)"
                else:
                    say("  مفيش Chrome على الجهاز — سبت الصفحة زي ما هي")
            strategies[page["strategy"]] = strategies.get(page["strategy"], 0) + 1
            page_rows = page["rows"]
            if not page_rows and page["text"] and use_llm and llm.available():
                say("  مفيش استخراج مباشر، بجرّب الموديل على نص الصفحة")
                page_rows = await llm.structure(page["text"], query, fields)
                if page_rows:
                    strategies["llm"] = strategies.get("llm", 0) + 1
            say(f"  {len(page_rows)} صف ({page['strategy']})")
            for row in page_rows:
                row.setdefault("source_page", got["url"])
            rows.extend(page_rows)

        rows = dedupe(rows)
        if len(set(sources)) <= 1:  # one page: the source column is just noise
            for row in rows:
                row.pop("source_page", None)
        if fields:
            columns = order_columns(rows, [f for f in fields if f in {k for r in rows for k in r}])
        else:
            columns = order_columns(rows)
        say(f"الإجمالي بعد شيل التكرار: {len(rows)} صف")

        out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        os.makedirs(out_dir, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        xlsx = os.path.join(out_dir, f"qataf-{stamp}.xlsx")
        meta = {
            "query": query,
            "title": (query[:28] if not discover.looks_like_url(query) else "Data"),
            "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "sources": sources,
        }
        if rows:
            export.build(rows, columns, meta, xlsx)
        return {
            "rows": rows,
            "columns": columns,
            "sources": sources,
            "strategies": strategies,
            "xlsx": xlsx if rows else "",
            "seconds": round(time.time() - started, 1),
            "meta": meta,
        }
    finally:
        await fetcher.aclose()


def run_sync(query: str, fields=None, max_pages: int = 5, use_llm: bool = True,
             render_js: bool = True, log=None) -> dict:
    return asyncio.run(run(query, fields, max_pages, use_llm, render_js, log))
