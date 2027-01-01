"""Manners and walls: robots.txt, and stopping at a login or a challenge."""
from __future__ import annotations

import urllib.parse
import urllib.robotparser

_CACHE: dict[str, urllib.robotparser.RobotFileParser | None] = {}
UA = "Qataf/1.0 (+open source scraper)"

WALL_MARKERS = (
    "sign in to continue", "log in to continue", "please sign in", "you must be logged in",
    "create an account to continue", "captcha", "are you a robot", "verify you are human",
    "checking your browser", "access denied", "unusual traffic", "enable javascript and cookies",
)


def robots(url: str, timeout: int = 8) -> bool | None:
    """True when robots.txt allows this path, False when it says no, None when it cannot say."""
    try:
        parts = urllib.parse.urlsplit(url)
        root = f"{parts.scheme}://{parts.netloc}"
    except Exception:
        return None
    parser = _CACHE.get(root, "missing")  # type: ignore[assignment]
    if parser == "missing":
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(root + "/robots.txt")
        try:
            import httpx

            resp = httpx.get(root + "/robots.txt", timeout=timeout, headers={"User-Agent": UA})
            if resp.status_code != 200:
                _CACHE[root] = None
                return None
            parser.parse(resp.text.splitlines())
        except Exception:
            _CACHE[root] = None
            return None
        _CACHE[root] = parser
    if parser is None:
        return None
    try:
        return parser.can_fetch(UA, url)
    except Exception:
        return None


def wall(html: str, status: int = 200) -> str | None:
    """A login wall or a challenge, named, so the run stops instead of hammering it."""
    if status in (401, 403, 429):
        return f"the site answered {status}"
    if not html:
        return None
    head = html[:20000].lower()
    for marker in WALL_MARKERS:
        if marker in head:
            return f"the page shows a wall ({marker})"
    return None
