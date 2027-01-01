"""The run: input -> rows -> Excel."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
import urllib.parse

import httpx

from . import paths, discover, export, fetch, learn, llm, media, places, politeness, recipes
from .extract import dedupe, extract, order_columns
from .fetch import Fetcher


async def _open(fetcher, link: str, escalate: bool = True) -> str:
    """One page for a row's own link: one try, a short gap, Scrapling when it is turned away."""
    if fetcher is not None:
        got = await fetcher.get(link, attempts=1, escalate=escalate, gap=0.25, timeout=12)
        return got["html"] if not got["error"] else ""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
            resp = await client.get(link)
        return resp.text if resp.status_code == 200 else ""
    except Exception:
        return ""


async def _detail(rows: list[dict], say, limit: int = 12, fetcher=None,
                  budget: float = 30.0) -> list[dict]:
    """Open each item's own page for the fields a listing never shows."""
    done = 0
    deadline = time.monotonic() + budget
    for row in rows:
        if done >= limit:
            break
        if time.monotonic() > deadline:
            say(f"  stopped after {done} item pages so the run stays quick")
            break
        link = str(row.get("link") or "")
        if not link.startswith("http"):
            continue
        done += 1
        say(f"  item {done}/{min(limit, len(rows))}: {link[:70]}")
        html = await _open(fetcher, link)
        if not html:
            say("    could not open this item, left the row as it is")
            continue
        extra = learn.detail_fields(html, link)
        for key, value in extra.items():
            if key in ("image", "gallery", "video"):
                if not row.get(key) or row.get(key) in ("no image found", "no video found"):
                    row[key] = value
            elif not row.get(key):
                row[key] = value
    return rows


async def _enrich_media(rows: list[dict], say, limit: int = 20, fetcher=None,
                        budget: float = 25.0) -> list[dict]:
    """Open each row's page once: its pictures and any direct video link."""
    done = 0
    deadline = time.monotonic() + budget
    for row in rows:
        link = str(row.get("link") or "")
        if not link.startswith("http") or "openstreetmap.org" in link:
            continue
        if done >= limit:
            break
        if row.get("image") and row.get("image") != media.NO_IMAGE:
            continue  # the listing already gave a picture; no need to open its page
        if time.monotonic() > deadline:
            say(f"  stopped looking for pictures after {done} pages so the run stays quick")
            break
        done += 1
        html = await _open(fetcher, link, escalate=False)
        if not html:
            continue
        imgs = media.gallery(html, link)
        vids = media.videos(html, link)
        if imgs:
            if not row.get("image"):
                row["image"] = imgs[0]
            row["gallery"] = ", ".join(imgs)
        if vids:
            row["video"] = ", ".join(vids)
    media.say_missing(rows)
    if rows:
        have = sum(1 for r in rows if r.get("image") and r.get("image") != media.NO_IMAGE)
        missing = sum(1 for r in rows if r.get("image") == media.NO_IMAGE)
        say(f"Media: {have} of {len(rows)} rows have an image, {missing} say none was found, "
            f"the rest are blank because the page has no image field")
    return rows


async def run(query: str, fields: list[str] | None = None, max_pages: int = 5,
              use_llm: bool = True, render_js: bool = True, log=None,
              thumbnails: bool = False, paginate: bool = True, detail: bool = False,
              detail_limit: int = 12, signed_in: bool = False) -> dict:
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
    if fetcher.use_scrapling and fetch.scrapling_ready():
        say(f"Scrapling {fetch.scrapling_version()} is on: a page that turns a plain client away gets a second try")
    else:
        say(fetch.scrapling_note() + " — the plain client is all there is")
    say(f"Last resort: {fetch.firecrawl_note()}")
    try:
        lines = [ln.strip() for ln in query.splitlines() if ln.strip()]
        urls = [ln for ln in lines if discover.looks_like_url(ln)]

        if lines and len(urls) == len(lines):
            seeds = [{"url": discover.normalize_url(u), "title": ""} for u in urls[:max(1, max_pages)]]
            say(f"{len(seeds)} links:")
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
                        say("Planned search: " + " | ".join(queries))
                    if plan.get("fields") and not fields:
                        fields = plan["fields"]
                        say("Suggested columns: " + ", ".join(fields))
                for q in queries:
                    say(f"Searching: {q}")
                    found = await discover.search(fetcher, q, limit=max(2, max_pages // len(queries) + 1))
                    if not found:
                        say("  no search results: this needs a search key (Brave/Tavily), or run it from a home connection")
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
                    say(f"Opening {len(seeds)} pages")

        queue = list(seeds)
        opened: set[str] = set()
        page_cap = max(1, max_pages)
        while queue and len(opened) < page_cap:
            seed = queue.pop(0)
            url = seed["url"]
            if url in opened:
                continue
            opened.add(url)
            if len(opened) > 1:
                say(f"page {len(opened)} of {page_cap}")
            say(f"→ {url}")
            allowed = politeness.robots(url)
            if allowed is False:
                say("  robots.txt says no for this page, so I did not open it")
                strategies["robots-skip"] = strategies.get("robots-skip", 0) + 1
                continue
            got = await fetcher.get(url)
            if not got["error"] and got.get("via") in ("scrapling", "firecrawl"):
                kb = max(1, len(got["html"]) // 1024)
                if got["via"] == "scrapling":
                    say(f"  the plain client was turned away, Scrapling fetched it (HTTP {got['status']}, {kb} KB)")
                else:
                    say(f"  both the plain client and Scrapling were turned away, Firecrawl fetched it (HTTP {got['status']}, {kb} KB)")
            if signed_in and not got["error"]:
                reason = politeness.wall(got["html"], 200)
                if reason:
                    say(f"  {reason}: opening it in his own signed-in Chrome instead")
                    dom = fetch.render(got["url"])
                    if dom:
                        got = {"url": got["url"], "html": dom, "error": ""}
                        reason = politeness.wall(dom, 200)
                    if reason:
                        say(f"  stopped: {reason}. Not retrying this page.")
                        strategies["wall"] = strategies.get("wall", 0) + 1
                        continue
            if got["error"]:
                say(f"  failed: {got['error']}")
                continue
            sources.append(got["url"])
            recipe = recipes.for_domain(got["url"])
            if recipe:
                recipe_rows = learn.extract(got["html"], got["url"], recipe["fields"])
                if recipe_rows:
                    recipes.touch(recipe["id"])
                    strategies["recipe"] = strategies.get("recipe", 0) + 1
                    say(f"  {len(recipe_rows)} rows from the saved recipe for {recipe['domain']}")
                    for row in recipe_rows:
                        row.setdefault("source_page", got["url"])
                    rows.extend(recipe_rows)
                    if paginate and len(opened) < page_cap:
                        nxt = discover.next_page(got["html"], got["url"])
                        if nxt and nxt not in opened:
                            say(f"  next page: {nxt}")
                            queue.append({"url": nxt, "title": ""})
                    continue
                strategies["recipe-miss"] = strategies.get("recipe-miss", 0) + 1
                say(f"  the saved recipe for {recipe['domain']} matched nothing on this page: the page changed, so nothing was guessed")
                continue
            page = extract(got["html"], got["url"])
            if (len(page["rows"]) < 3 and got.get("via") != "scrapling"
                    and fetcher.use_scrapling and fetch.scrapling_ready()):
                say("  almost nothing in that page, asking again with a browser fingerprint")
                alt = await fetcher.strong(got["url"])
                if alt["html"] and not alt["error"]:
                    alt_page = extract(alt["html"], alt["url"])
                    if len(alt_page["rows"]) > len(page["rows"]):
                        say(f"  Scrapling got {len(alt_page['rows'])} rows where the plain client got {len(page['rows'])}")
                        page = alt_page
                        got = {**got, "url": alt["url"], "html": alt["html"],
                               "status": alt["status"], "via": "scrapling"}
                else:
                    say(f"  Scrapling could not open it either: {alt['error'] or 'empty page'}")
            if (len(page["rows"]) < 3 and got.get("via") not in ("firecrawl",)
                    and fetch.firecrawl_ready()):
                say("  still nothing usable, asking Firecrawl to render the page")
                alt = await fetcher.firecrawl(got["url"])
                if alt["html"] and not alt["error"]:
                    alt_page = extract(alt["html"], alt["url"])
                    if len(alt_page["rows"]) > len(page["rows"]):
                        say(f"  Firecrawl got {len(alt_page['rows'])} rows where the others got {len(page['rows'])}")
                        page = alt_page
                        got = {**got, "url": alt["url"], "html": alt["html"],
                               "status": alt["status"], "via": "firecrawl"}
                else:
                    say(f"  Firecrawl could not open it either: {alt['error'] or 'empty page'}")
            if len(page["rows"]) < 3 and render_js:
                say("  the page builds itself with JavaScript, opening it in Chrome")
                dom = fetch.render(got["url"])
                if dom:
                    rendered = extract(dom, got["url"])
                    if len(rendered["rows"]) > len(page["rows"]):
                        page = rendered
                        page["strategy"] = "cards (js)"
                else:
                    say("  no Chrome on this machine, left the page as it is")
            strategies[page["strategy"]] = strategies.get(page["strategy"], 0) + 1
            page_rows = page["rows"]
            if not page_rows and page["text"] and use_llm and llm.available():
                say("  no direct extraction, trying the model on the page text")
                page_rows = await llm.structure(page["text"], query, fields)
                if page_rows:
                    strategies["llm"] = strategies.get("llm", 0) + 1
            say(f"  {len(page_rows)} rows ({page['strategy']})")
            for row in page_rows:
                row.setdefault("source_page", got["url"])
            rows.extend(page_rows)
            if paginate and len(opened) < page_cap:
                nxt = discover.next_page(got["html"], got["url"])
                if nxt and nxt not in opened:
                    say(f"  next page: {nxt}")
                    queue.append({"url": nxt, "title": ""})

        if detail and rows:
            rows = await _detail(rows, say, detail_limit, fetcher)
        rows = dedupe(rows)
        if rows and (seeds or strategies.get("web")):
            rows = await _enrich_media(rows, say, fetcher=fetcher)
        else:
            media.say_missing(rows)
        # the per-row notes about whether a page even offered an image field are
        # for this decision only; they never reach the table or the Excel
        rows = [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]
        if len(set(sources)) <= 1:
            for row in rows:
                row.pop("source_page", None)
        if fields:
            present = {k for r in rows for k in r}
            columns = order_columns(rows, [f for f in fields if f in present])
        else:
            columns = order_columns(rows)
        say(f"Total after removing duplicates: {len(rows)} rows")

        out_dir = paths.data_dir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        xlsx = os.path.join(out_dir, f"qataf-{stamp}.xlsx")
        title = place_note or (query[:28] if not discover.looks_like_url(query) else "Data")
        meta = {
            "query": query,
            "title": title,
            "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "sources": sources,
            "attribution": attribution,
            "thumbnails": thumbnails,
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
             render_js: bool = True, log=None, thumbnails: bool = False,
             paginate: bool = True, detail: bool = False, detail_limit: int = 12,
             signed_in: bool = False) -> dict:
    return asyncio.run(run(query, fields, max_pages, use_llm, render_js, log, thumbnails,
                           paginate, detail, detail_limit, signed_in))
