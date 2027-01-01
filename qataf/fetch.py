"""Fetching layer: polite, retrying, proxy-ready, and browser-grade when a site says no."""
from __future__ import annotations

import asyncio
import logging
import os
import time
import urllib.parse
import urllib.robotparser

import httpx

from . import politeness

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
    "Upgrade-Insecure-Requests": "1",
}


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "")


def _usable_page(ctype: str) -> bool:
    ctype = (ctype or "").lower()
    return "html" in ctype or "xml" in ctype or "json" in ctype


# --- Scrapling ---------------------------------------------------------------
# Plenty of sites turn away a plain HTTP client whatever the headers say: they
# read the TLS fingerprint and answer 403, or hand back a "checking your
# browser" shell. Scrapling's fetcher speaks through curl_cffi with a real
# browser's TLS/HTTP2 signature, so those pages come back as the page a person
# would see. It is optional: without it the tool works exactly as before.
_SCRAPLING: dict = {"checked": False, "fetcher": None, "version": "", "error": ""}


def scrapling_fetcher():
    """Scrapling's HTTP fetcher, imported once, or None when it is not installed."""
    if not _SCRAPLING["checked"]:
        _SCRAPLING["checked"] = True
        try:
            logging.getLogger("scrapling").setLevel(logging.WARNING)
            from scrapling.fetchers import Fetcher as _ScraplingFetcher

            import scrapling as _scrapling

            _SCRAPLING["fetcher"] = _ScraplingFetcher
            _SCRAPLING["version"] = str(getattr(_scrapling, "__version__", "") or "")
        except Exception as exc:  # noqa: BLE001 - optional dependency
            _SCRAPLING["fetcher"] = None
            _SCRAPLING["error"] = f"{type(exc).__name__}: {exc}"
    return _SCRAPLING["fetcher"]


def scrapling_ready() -> bool:
    return scrapling_fetcher() is not None


def scrapling_version() -> str:
    scrapling_fetcher()
    return _SCRAPLING["version"]


def scrapling_note() -> str:
    """One line for the run log and the health check."""
    if scrapling_ready():
        return f"Scrapling {_SCRAPLING['version']}".strip()
    return f"Scrapling not available ({_SCRAPLING['error'] or 'not installed'})"


def scrapling_get(url: str, timeout: float = 30.0, proxy: str | None = None) -> dict:
    """One page through Scrapling. Same shape as the plain fetch, plus `via`."""
    fetcher = scrapling_fetcher()
    if fetcher is None:
        return {"url": url, "status": 0, "html": "", "error": "Scrapling is not installed here",
                "via": "scrapling"}
    kwargs: dict = {
        "timeout": max(10.0, float(timeout)),
        "stealthy_headers": True,
        "follow_redirects": True,
    }
    if proxy:
        kwargs["proxy"] = proxy
    try:
        resp = fetcher.get(url, **kwargs)
    except Exception as exc:  # noqa: BLE001 - surfaced to the run log
        return {"url": url, "status": 0, "html": "", "error": f"{type(exc).__name__}: {exc}",
                "via": "scrapling"}
    status = int(getattr(resp, "status", 0) or 0)
    body = getattr(resp, "html_content", b"") or b""
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode(getattr(resp, "encoding", None) or "utf-8", "ignore")
    html = body if isinstance(body, str) else str(body)
    try:
        ctype = str(resp.headers.get("content-type", ""))
    except Exception:  # noqa: BLE001
        ctype = ""
    final = str(getattr(resp, "url", "") or url)
    if status and status < 400 and ctype and not _usable_page(ctype):
        return {"url": final, "status": status, "html": "", "via": "scrapling",
                "error": f"not a page ({ctype})"}
    return {"url": final, "status": status, "html": html, "via": "scrapling",
            "error": f"HTTP {status}" if status >= 400 else ""}


# --- Firecrawl ---------------------------------------------------------------
# The last resort: when the plain client AND Scrapling are both turned away, or
# both come back with a shell that holds no data, Firecrawl renders the page in
# a real browser on its own side and hands back the HTML. It works keyless (no
# account, no key) with a free daily cap per IP address; a FIRECRAWL_API_KEY,
# when one is set, just raises that cap.
FIRECRAWL_URL = os.environ.get("FIRECRAWL_API_URL", "https://api.firecrawl.dev/v2/scrape")
_FIRECRAWL: dict = {"blocked_until": 0.0, "note": ""}


def firecrawl_ready() -> bool:
    if not _bool_env("USE_FIRECRAWL", True):
        return False
    return time.monotonic() >= _FIRECRAWL["blocked_until"]


def firecrawl_note() -> str:
    if not _bool_env("USE_FIRECRAWL", True):
        return "Firecrawl is off (USE_FIRECRAWL=0)"
    if time.monotonic() < _FIRECRAWL["blocked_until"]:
        return _FIRECRAWL["note"] or "Firecrawl is resting after its daily cap"
    key = os.environ.get("FIRECRAWL_API_KEY")
    return "Firecrawl keyless" if not key else "Firecrawl with a key"


def firecrawl_get(url: str, timeout: float = 60.0) -> dict:
    """One page through Firecrawl's scrape API. Same shape as the others."""
    if not _bool_env("USE_FIRECRAWL", True):
        return {"url": url, "status": 0, "html": "", "error": "Firecrawl is off", "via": "firecrawl"}
    if not firecrawl_ready():
        return {"url": url, "status": 0, "html": "", "via": "firecrawl",
                "error": _FIRECRAWL["note"] or "Firecrawl's daily cap is used up"}
    payload = {
        "url": url,
        "formats": ["html"],
        "onlyMainContent": False,
        "timeout": int(min(60.0, max(15.0, timeout)) * 1000),
    }
    headers = {"content-type": "application/json"}
    key = os.environ.get("FIRECRAWL_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        resp = httpx.post(FIRECRAWL_URL, json=payload, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - surfaced to the run log
        return {"url": url, "status": 0, "html": "", "via": "firecrawl",
                "error": f"{type(exc).__name__}: {exc}"}
    if resp.status_code == 429:
        _FIRECRAWL["blocked_until"] = time.monotonic() + 900
        _FIRECRAWL["note"] = "Firecrawl's keyless daily cap is used up (429)"
        return {"url": url, "status": 429, "html": "", "via": "firecrawl",
                "error": "Firecrawl's keyless daily cap is used up (429)"}
    if resp.status_code >= 400:
        return {"url": url, "status": resp.status_code, "html": "", "via": "firecrawl",
                "error": f"HTTP {resp.status_code} from Firecrawl"}
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return {"url": url, "status": resp.status_code, "html": "", "via": "firecrawl",
                "error": "Firecrawl answered something that is not JSON"}
    data = body.get("data") or {}
    html = data.get("html") or ""
    final = str((data.get("metadata") or {}).get("url") or url)
    if not html:
        return {"url": final, "status": resp.status_code, "html": "", "via": "firecrawl",
                "error": body.get("error") or "Firecrawl returned no page"}
    return {"url": final, "status": int((data.get("metadata") or {}).get("statusCode") or 200),
            "html": html, "via": "firecrawl", "error": ""}


def turned_away(res: dict | None) -> bool:
    """Would a person see more here than we did? True when the page is worth a second try."""
    if not res:
        return True
    status = int(res.get("status") or 0)
    html = res.get("html") or ""
    if res.get("error"):
        return True
    if status == 0 or status in (401, 403, 407, 429) or status >= 500:
        return True
    if len(html) < 1500:
        return True
    return politeness.wall(html, status) is not None


def better(alt: dict | None, current: dict | None) -> bool:
    """Is the second attempt worth keeping?"""
    if not alt or alt.get("error") or not alt.get("html"):
        return False
    if not current or current.get("error"):
        return True
    return len(alt["html"]) > len(current.get("html") or "")


def _plain_get_sync(url: str, timeout: float = 30.0) -> dict:
    proxy = os.environ.get("PROXY_URL") or None
    try:
        with httpx.Client(headers=HEADERS, timeout=timeout, follow_redirects=True,
                          proxy=proxy) as client:
            resp = client.get(url)
        ctype = resp.headers.get("content-type", "")
        if ctype and not _usable_page(ctype):
            return {"url": str(resp.url), "status": resp.status_code, "html": "",
                    "error": f"not a page ({ctype})", "via": "plain"}
        return {"url": str(resp.url), "status": resp.status_code, "html": resp.text,
                "error": f"HTTP {resp.status_code}" if resp.status_code >= 400 else "", "via": "plain"}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "status": 0, "html": "", "error": f"{type(exc).__name__}: {exc}",
                "via": "plain"}


def smart_get_sync(url: str, timeout: float = 30.0) -> dict:
    """One page, best effort: the plain client, then Scrapling when it was turned away."""
    res = _plain_get_sync(url, timeout)
    if turned_away(res) and scrapling_ready():
        alt = scrapling_get(res.get("url") or url, timeout)
        if better(alt, res):
            res = alt
    if turned_away(res) and firecrawl_ready():
        alt = firecrawl_get(res.get("url") or url, timeout)
        if better(alt, res):
            return alt
    return res


class Fetcher:
    """One shared client, per-domain politeness, robots.txt respected by default."""

    def __init__(
        self,
        proxy: str | None = None,
        respect_robots: bool | None = None,
        min_gap: float | None = None,
        timeout: float = 15.0,
        use_scrapling: bool | None = None,
    ) -> None:
        proxy = proxy or os.environ.get("PROXY_URL") or None
        self.proxy = proxy
        self.respect_robots = (
            _bool_env("RESPECT_ROBOTS", True) if respect_robots is None else respect_robots
        )
        self.use_scrapling = _bool_env("USE_SCRAPLING", True) if use_scrapling is None else use_scrapling
        self.min_gap = float(os.environ.get("MIN_GAP_SECONDS", "1.2")) if min_gap is None else min_gap
        self.timeout = timeout
        self._last_hit: dict[str, float] = {}
        self._scrapling_hosts: set[str] = set()
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = asyncio.Lock()
        self._client = httpx.AsyncClient(
            headers=HEADERS,
            timeout=timeout,
            follow_redirects=True,
            proxy=proxy,
            http2=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _wait_turn(self, host: str, gap: float | None = None) -> None:
        gap = self.min_gap if gap is None else gap
        async with self._lock:
            last = self._last_hit.get(host, 0.0)
            delta = time.monotonic() - last
            if delta < gap:
                await asyncio.sleep(gap - delta)
            self._last_hit[host] = time.monotonic()

    async def _allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urllib.parse.urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                resp = await self._client.get(f"{host}/robots.txt", timeout=8.0)
                if resp.status_code == 200 and "text" in resp.headers.get("content-type", "text/plain"):
                    rp.parse(resp.text.splitlines())
                else:
                    rp = None
            except Exception:
                rp = None
            self._robots[host] = rp
        rp = self._robots[host]
        if rp is None:
            return True
        try:
            return rp.can_fetch(UA, url)
        except Exception:
            return True

    async def _plain_get(self, url: str, attempts: int = 3, gap: float | None = None,
                         timeout: float | None = None) -> dict:
        host = urllib.parse.urlsplit(url).netloc
        last_err = ""
        for i in range(attempts):
            await self._wait_turn(host, gap)
            try:
                resp = await self._client.get(url, timeout=timeout) if timeout else await self._client.get(url)
                if resp.status_code in (403, 429) or resp.status_code >= 500:
                    last_err = f"HTTP {resp.status_code}"
                    await asyncio.sleep(1.5 * (i + 1))
                    continue
                ctype = resp.headers.get("content-type", "")
                if not _usable_page(ctype):
                    return {"url": str(resp.url), "status": resp.status_code, "html": "",
                            "error": f"not a page ({ctype or 'unknown type'})", "via": "plain"}
                return {"url": str(resp.url), "status": resp.status_code, "html": resp.text,
                        "error": "", "via": "plain"}
            except (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError) as exc:
                # a slow or refusing connection is what Scrapling is for: hand it over
                last_err = f"{type(exc).__name__}: {exc}"
                break
            except Exception as exc:  # noqa: BLE001 - surfaced to the run log
                last_err = f"{type(exc).__name__}: {exc}"
                await asyncio.sleep(1.0 * (i + 1))
        return {"url": url, "status": 0, "html": "", "error": last_err or "fetch failed", "via": "plain"}

    async def strong(self, url: str, gap: float | None = None) -> dict:
        """Ask again with a browser's fingerprint, whatever the plain client said."""
        if not self.use_scrapling or not scrapling_ready():
            return {"url": url, "status": 0, "html": "", "error": "Scrapling is not installed here",
                    "via": "scrapling"}
        host = urllib.parse.urlsplit(url).netloc
        await self._wait_turn(host, gap)
        return await asyncio.to_thread(scrapling_get, url, max(self.timeout, 30.0), self.proxy)

    async def get(self, url: str, attempts: int = 2, ignore_robots: bool = False,
                  escalate: bool = True, gap: float | None = None,
                  timeout: float | None = None) -> dict:
        # ignore_robots is only used for search-engine queries: robots.txt governs
        # crawlers, not a person typing a query, and search engines block it anyway.
        if not ignore_robots and not await self._allowed(url):
            return {"url": url, "status": 0, "html": "", "error": "blocked by robots.txt", "via": "robots"}
        host = urllib.parse.urlsplit(url).netloc
        if escalate and self.use_scrapling and host in self._scrapling_hosts:
            # this host already turned the plain client away once: do not waste a
            # timeout on every item page behind it
            alt = await self.strong(url, gap)
            if alt["html"] and not alt["error"]:
                return alt
        result = await self._plain_get(url, attempts, gap, timeout)
        if escalate and self.use_scrapling and turned_away(result):
            alt = await self.strong(result.get("url") or url, gap)
            if better(alt, result):
                if host:
                    self._scrapling_hosts.add(host)
                result = alt
        if escalate and turned_away(result) and firecrawl_ready():
            alt = await self.firecrawl(result.get("url") or url, gap)
            if better(alt, result):
                return alt
        return result

    async def firecrawl(self, url: str, gap: float | None = None) -> dict:
        """Last resort: Firecrawl's browser, when the other two were turned away."""
        if not firecrawl_ready():
            return {"url": url, "status": 0, "html": "", "via": "firecrawl",
                    "error": firecrawl_note()}
        host = urllib.parse.urlsplit(url).netloc
        await self._wait_turn(host, gap)
        return await asyncio.to_thread(firecrawl_get, url, max(60.0, self.timeout))

    async def post_form(self, url: str, data: dict) -> dict:
        host = urllib.parse.urlsplit(url).netloc
        await self._wait_turn(host)
        try:
            resp = await self._client.post(url, data=data)
            return {"url": str(resp.url), "status": resp.status_code, "html": resp.text, "error": ""}
        except Exception as exc:  # noqa: BLE001
            return {"url": url, "status": 0, "html": "", "error": f"{type(exc).__name__}: {exc}"}


# --- JS rendering -------------------------------------------------------------
# Many listing pages build their cards in JavaScript, so the HTML we get over
# HTTP is an empty shell. We reuse the Chrome already installed on the machine
# instead of pulling a browser engine into the project.
CHROME_CANDIDATES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
    "chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


def chrome_path() -> str | None:
    import shutil

    for name in CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
        if name.startswith("/") and os.path.exists(name):
            return name
    return None


def render(url: str, wait_ms: int = 6000, timeout: float = 45.0) -> str:
    """Return the DOM after JavaScript runs. Empty string when Chrome is absent."""
    import subprocess

    exe = chrome_path()
    if not exe:
        return ""
    cmd = [
        exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
        f"--virtual-time-budget={wait_ms}", "--dump-dom", url,
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout or ""
    except Exception:
        return ""
