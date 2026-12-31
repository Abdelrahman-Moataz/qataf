"""The run: input -> rows -> Excel."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
import urllib.parse

import httpx

from . import discover, export, fetch, llm, places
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
    attribution = ""
    place_note = ""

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
            # 1) A category + a place is answered straight from OpenStreetMap:
            #    no search engine, no scraping, structured rows already.
            async with httpx.AsyncClient() as client:
                osm = await places.lookup(client, query, limit=min(300, max(60, max_pages * 60)), log=say)
            if osm and len(osm["rows"]) >= 3:
                rows = osm["rows"]
                sources.append(osm["place"])
                strategies["osm"] = 1
                attribution = osm["attribution"]
                place_note = f"{osm['label']} — {osm['place']}"
            seeds = []
            if not rows:
                # 2) Otherwise: web search, then scrape the top pages.
                queries = [query]
                if use_llm and llm.available():
                    plan = await llm.plan(query)
                    if plan.get("queries"):
                        queries = plan["queries"][:2]
                        say("خططت البحث: " + " | ".join(queries))
                    if plan.get("fields") and not fields:
                        fields = plan["fields"]
                        say("الأعمدة المقترحة: " + ", ".join(fields))
                for q in queries:
                    say(f"بدوّر: {q}")
                    found = await discover.search(fetcher, q, limit=max(2, max_pages // len(queries) + 1))
                    if not found:
                        say("  مفيش نتايج بحث — محتاج مفتاح بحث (Brave/Tavily) أو جرّب من نت البيت")
                    seeds.extend(found)
                    if len(seeds) >= max_pages:
                        break
                seen_hosts, trimmed = set(), []
                for s_ in seeds:
                    host = urllib.parse.urlsplit(s_["url"]).netloc
                    if host in seen_hosts:
                        continue
                    seen_hosts.add(host)
                    trimmed.append(s_)
                seeds = trimmed[:max_pages]
                if seeds:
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
        if len(set(sources)) <= 1:
            for row in rows:
                row.pop("source_page", None)
        if fields:
            present = {k for r in rows for k in r}
            columns = order_columns(rows, [f for f in fields if f in present])
        else:
            columns = order_columns(rows)
        say(f"الإجمالي بعد شيل التكرار: {len(rows)} صف")

        out_dir = os.environ.get("QATAF_DATA_DIR") or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        os.makedirs(out_dir, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        xlsx = os.path.join(out_dir, f"qataf-{stamp}.xlsx")
        title = place_note or (query[:28] if not discover.looks_like_url(query) else "Data")
        meta = {
            "query": query,
            "title": title,
            "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "sources": sources,
            "attribution": attribution,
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
