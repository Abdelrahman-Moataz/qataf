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
import re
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


NEXT_TEXT = ("next", "next page", "next ›", "›", "»", "→", "older", "older posts", "more")

# A footer full of legal and account links is what a loose "next" guess follows.
# None of these is ever the next page of a listing.
JUNK_WORDS = (
    "privacy", "terms", "term", "about", "contact", "login", "log-in", "signin", "sign-in",
    "signup", "sign-up", "register", "help", "faq", "cookie", "legal", "policy", "imprint",
    "sitemap", "careers", "advertise", "newsletter", "subscribe", "cart", "checkout",
    "account", "wishlist", "returns", "shipping", "support", "unsubscribe", "accessibility",
)

PAGINATION_HINTS = (
    "paginat", "pager", "page-nav", "pagenav", "page-numbers", "pagenumbers", "pages",
    "paging", "page-links", "pagelinks", "pagination",
)

PAGE_PARAMS = (
    "page", "p", "pg", "pageno", "pagenum", "page_number", "pagenumber", "paged",
    "start", "offset", "pi", "pn",
)

_PAGE_IN_PATH = re.compile(r"/page[-_/]?(\d+)(?:\.html?|/)?$", re.I)
_NUMBERED_PATH = re.compile(r"/p(?:age)?[-_]?(\d+)/?$", re.I)


def _page_number(url: str) -> int | None:
    """The page number a URL names, or None when it names none (so it is page one)."""
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parts.query)
    for key, values in query.items():
        if key.lower() in PAGE_PARAMS and values and values[0].strip().isdigit():
            return int(values[0].strip())
    for pattern in (_PAGE_IN_PATH, _NUMBERED_PATH):
        found = pattern.search(parts.path)
        if found:
            return int(found.group(1))
    return None


def _looks_junk(text: str, url: str) -> bool:
    haystack = " ".join([text or "", urllib.parse.urlsplit(url).path, urllib.parse.urlsplit(url).query]).lower()
    return any(word in haystack for word in JUNK_WORDS)


def _in_pagination(el) -> bool:
    """Is this link inside something the page itself calls pagination?"""
    node = el
    while node is not None and getattr(node, "name", None) not in (None, "[document]", "html", "body"):
        name = (node.name or "").lower()
        label = " ".join([
            " ".join(node.get("class") or []),
            str(node.get("id") or ""),
            str(node.get("role") or ""),
            str(node.get("aria-label") or ""),
            str(node.get("data-testid") or ""),
        ]).lower()
        if name == "nav" and ("pag" in label or label.strip() in ("", "pagination")):
            return True
        if any(hint in label for hint in PAGINATION_HINTS):
            return True
        node = node.parent
    return False


def _usable(href: str, base: str) -> str | None:
    """Absolute URL when the link can be the next page of this listing, else None."""
    href = (href or "").strip()
    if not href or href.startswith("#") or href.lower().startswith(("javascript:", "mailto:", "tel:")):
        return None
    target = urllib.parse.urljoin(base, href)
    parts, home = urllib.parse.urlsplit(target), urllib.parse.urlsplit(base)
    if parts.scheme not in ("http", "https") or parts.netloc != home.netloc:
        return None
    if target.split("#")[0] == base.split("#")[0]:
        return None
    return target


def next_page(html: str, base: str) -> str | None:
    """The next page of a listing, or None when the page does not really say what it is.

    rel=next first; then a link inside a pagination container whose number actually
    moves forward. A footer or legal link is never taken for the next page.
    """
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        return None

    here = _page_number(base) or 1

    def forward(target: str, text: str) -> bool:
        if _looks_junk(text, target):
            return False
        number = _page_number(target)
        return number is not None and number > here

    # 1) rel="next" is the page saying so itself.
    for tag in ("a", "link", "area"):
        for el in soup.find_all(tag):
            rel = " ".join(el.get("rel") or []).lower()
            if "next" in rel:
                target = _usable(el.get("href"), base)
                if target and not _looks_junk(el.get_text(" ", strip=True), target):
                    return target

    # 2) only links the page itself marks as pagination.
    numbered, labelled = [], []
    for el in soup.find_all("a", href=True):
        if not _in_pagination(el):
            continue
        target = _usable(el.get("href"), base)
        if not target:
            continue
        text = (el.get_text(" ", strip=True) or "").strip()
        marks = " ".join([text.lower(), str(el.get("aria-label") or "").lower(),
                          " ".join(el.get("class") or []).lower()])
        if any(word in marks for word in NEXT_TEXT) and not _looks_junk(text, target):
            labelled.append(target)
            continue
        if forward(target, text):
            number = _page_number(target)
            numbered.append((number, target))

    if numbered:
        wanted = here + 1
        for number, target in numbered:
            if number == wanted:
                return target
        numbered.sort(key=lambda pair: pair[0])
        return numbered[0][1]

    # 3) a "next" word inside the pagination block is enough on its own.
    for target in labelled:
        if not _looks_junk("", target):
            return target
    return None
