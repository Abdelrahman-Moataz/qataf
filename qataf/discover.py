"""Turn a phrase into candidate URLs.

Providers, in order of preference:
  brave    -> needs BRAVE_API_KEY   (free tier, clean JSON, best quality)
  tavily   -> needs TAVILY_API_KEY  (free tier)
  serpapi  -> needs SERPAPI_KEY
  bing     -> no key, HTML scraping, good enough for a first pass
"""
from __future__ import annotations

import base64
import json
import os
import urllib.parse

from bs4 import BeautifulSoup

from .fetch import Fetcher

JUNK_HOSTS = (
    "bing.com", "microsoft.com", "duckduckgo.com", "google.com", "facebook.com",
    "pinterest.", "youtube.com", "twitter.com", "x.com", "instagram.com",
    "tiktok.com", "linkedin.com/feed", "quora.com",
)


def looks_like_url(text: str) -> bool:
    t = text.strip()
    if t.startswith(("http://", "https://")):
        return True
    if " " in t:
        return False
    return "." in t and len(t.split(".")[-1]) <= 8


def normalize_url(text: str) -> str:
    t = text.strip()
    if not t.startswith(("http://", "https://")):
        t = "https://" + t
    return t


def _decode_bing(href: str) -> str:
    if "bing.com/ck/a" not in href:
        return href
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
    raw = (q.get("u") or [""])[0]
    if raw.startswith("a1"):
        raw = raw[2:]
    try:
        raw += "=" * (-len(raw) % 4)
        return base64.urlsafe_b64decode(raw).decode("utf-8", "ignore")
    except Exception:
        return href


async def _brave(fetcher: Fetcher, query: str, limit: int) -> list[dict]:
    key = os.environ.get("BRAVE_API_KEY")
    if not key:
        return []
    import httpx

    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": limit},
                headers={"X-Subscription-Token": key, "Accept": "application/json"},
            )
        if r.status_code != 200:
            return []
        items = (r.json().get("web") or {}).get("results") or []
        return [{"url": i.get("url", ""), "title": i.get("title", ""),
                 "snippet": i.get("description", "")} for i in items if i.get("url")]
    except Exception:
        return []


async def _tavily(query: str, limit: int) -> list[dict]:
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    import httpx

    try:
        async with httpx.AsyncClient(timeout=25) as c:
            r = await c.post("https://api.tavily.com/search",
                             json={"api_key": key, "query": query, "max_results": limit})
        if r.status_code != 200:
            return []
        return [{"url": i.get("url", ""), "title": i.get("title", ""),
                 "snippet": i.get("content", "")} for i in r.json().get("results", []) if i.get("url")]
    except Exception:
        return []


async def _serpapi(query: str, limit: int) -> list[dict]:
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        return []
    import httpx

    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get("https://serpapi.com/search",
                            params={"q": query, "num": limit, "api_key": key})
        if r.status_code != 200:
            return []
        return [{"url": i.get("link", ""), "title": i.get("title", ""),
                 "snippet": i.get("snippet", "")} for i in r.json().get("organic_results", []) if i.get("link")]
    except Exception:
        return []


async def _bing(fetcher: Fetcher, query: str, limit: int) -> list[dict]:
    out: list[dict] = []
    params = {"q": query, "count": max(limit + 4, 10), "setlang": "en"}
    got = await fetcher.get("https://www.bing.com/search?" + urllib.parse.urlencode(params),
                            ignore_robots=True)
    if not got["html"]:
        return out
    soup = BeautifulSoup(got["html"], "lxml")
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a")
        if not a or not a.get("href"):
            continue
        url = _decode_bing(a["href"])
        if not url.startswith("http"):
            continue
        snippet = li.select_one(".b_caption p") or li.select_one("p")
        out.append({"url": url, "title": a.get_text(" ", strip=True),
                    "snippet": snippet.get_text(" ", strip=True) if snippet else ""})
    return out


async def search(fetcher: Fetcher, query: str, limit: int = 5) -> list[dict]:
    provider = os.environ.get("SEARCH_PROVIDER", "").strip().lower()
    candidates: list[dict] = []
    if provider in ("brave", "tavily", "serpapi", "bing"):
        order = [provider]
    else:
        order = ["brave", "tavily", "serpapi", "bing"]
    for name in order:
        if name == "brave":
            candidates = await _brave(fetcher, query, limit)
        elif name == "tavily":
            candidates = await _tavily(query, limit)
        elif name == "serpapi":
            candidates = await _serpapi(query, limit)
        else:
            candidates = await _bing(fetcher, query, limit)
        if len(candidates) >= 2:
            break

    seen, clean = set(), []
    for item in candidates:
        url = item["url"]
        parts = urllib.parse.urlsplit(url)
        if any(j in url for j in JUNK_HOSTS):
            continue
        key = parts.netloc.replace("www.", "") + parts.path.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        clean.append(item)
        if len(clean) >= limit:
            break
    return clean


NEXT_TEXT = ("next", "next page", "›", "»", "→", ">", "older", "more")


def next_page(html: str, base: str) -> str | None:
    """The next page of a listing: rel=next first, then a link that says so, then the next number."""
    from bs4 import BeautifulSoup
    import urllib.parse as up

    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        return None

    def absolute(href: str) -> str:
        return up.urljoin(base, href or "")

    for tag, attr in (("a", "href"), ("link", "href")):
        for el in soup.find_all(tag):
            rel = " ".join(el.get("rel") or []).lower()
            if "next" in rel and el.get(attr):
                return absolute(el.get(attr))
    for el in soup.find_all("a", href=True):
        label = (el.get_text(" ", strip=True) or "").lower()
        marks = " ".join([label, str(el.get("aria-label") or "").lower(),
                          " ".join(el.get("class") or []).lower()])
        if any(word == label or word in marks for word in NEXT_TEXT):
            href = el["href"]
            if href and not href.startswith("#") and not href.lower().startswith("javascript"):
                return absolute(href)
    current = soup.find(attrs={"aria-current": True})
    if current is not None and current.get_text(strip=True).isdigit():
        want = str(int(current.get_text(strip=True)) + 1)
        for el in soup.find_all("a", href=True):
            if el.get_text(strip=True) == want:
                return absolute(el["href"])
    return None
