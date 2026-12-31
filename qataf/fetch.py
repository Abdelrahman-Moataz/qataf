"""Fetching layer: polite, retrying, proxy-ready."""
from __future__ import annotations

import asyncio
import os
import time
import urllib.parse
import urllib.robotparser

import httpx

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


class Fetcher:
    """One shared client, per-domain politeness, robots.txt respected by default."""

    def __init__(
        self,
        proxy: str | None = None,
        respect_robots: bool | None = None,
        min_gap: float | None = None,
        timeout: float = 25.0,
    ) -> None:
        proxy = proxy or os.environ.get("PROXY_URL") or None
        self.proxy = proxy
        self.respect_robots = (
            _bool_env("RESPECT_ROBOTS", True) if respect_robots is None else respect_robots
        )
        self.min_gap = float(os.environ.get("MIN_GAP_SECONDS", "1.2")) if min_gap is None else min_gap
        self._last_hit: dict[str, float] = {}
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

    async def _wait_turn(self, host: str) -> None:
        async with self._lock:
            last = self._last_hit.get(host, 0.0)
            delta = time.monotonic() - last
            if delta < self.min_gap:
                await asyncio.sleep(self.min_gap - delta)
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

    async def get(self, url: str, attempts: int = 3, ignore_robots: bool = False) -> dict:
        # ignore_robots is only used for search-engine queries: robots.txt governs
        # crawlers, not a person typing a query, and search engines block it anyway.
        if not ignore_robots and not await self._allowed(url):
            return {"url": url, "status": 0, "html": "", "error": "blocked by robots.txt"}
        host = urllib.parse.urlsplit(url).netloc
        last_err = ""
        for i in range(attempts):
            await self._wait_turn(host)
            try:
                resp = await self._client.get(url)
                if resp.status_code in (403, 429) or resp.status_code >= 500:
                    last_err = f"HTTP {resp.status_code}"
                    await asyncio.sleep(1.5 * (i + 1))
                    continue
                ctype = resp.headers.get("content-type", "")
                if "html" not in ctype and "xml" not in ctype and "json" not in ctype:
                    return {"url": str(resp.url), "status": resp.status_code, "html": "",
                            "error": f"not a page ({ctype or 'unknown type'})"}
                return {"url": str(resp.url), "status": resp.status_code, "html": resp.text, "error": ""}
            except Exception as exc:  # noqa: BLE001 - surfaced to the run log
                last_err = f"{type(exc).__name__}: {exc}"
                await asyncio.sleep(1.0 * (i + 1))
        return {"url": url, "status": 0, "html": "", "error": last_err or "fetch failed"}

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
