"""Pictures and videos that come with a page: the gallery, and direct video files."""
from __future__ import annotations

import re
import urllib.parse

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp", ".svg")
VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v", ".ogv")
EMBED_HOSTS = ("youtube.com/embed/", "player.vimeo.com/", "dailymotion.com/embed/", "player.twitch.tv/")

NO_IMAGE = "no image found"
NO_VIDEO = "no video found"

# A blank cell and a "found nothing" cell mean different things: blank is "this
# page has no image field at all, nothing to look for", the label is "there was
# an image field and it came back empty".
_IMG_TAG = re.compile(r"<img\b", re.I)
_VIDEO_TAG_HINT = re.compile(r"<video\b|og:video|twitter:player", re.I)

_META = re.compile(
    r"<meta[^>]+(?:property|name)=[\"'](og:image|og:image:secure_url|twitter:image|"
    r"og:video|og:video:secure_url|og:video:url|twitter:player)[\"'][^>]+content=[\"']([^\"']+)[\"']",
    re.I,
)
_META_R = re.compile(
    r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+(?:property|name)=[\"'](og:image|og:image:secure_url|"
    r"twitter:image|og:video|og:video:secure_url|og:video:url|twitter:player)[\"']",
    re.I,
)
_IMG_SRC = re.compile(r"<img[^>]+(?:data-src|data-original|data-lazy-src|src)=[\"']([^\"']+)[\"']", re.I)
_VIDEO_TAG = re.compile(r"<(?:video|source)[^>]+src=[\"']([^\"']+)[\"']", re.I)
_IFRAME = re.compile(r"<iframe[^>]+src=[\"']([^\"']+)[\"']", re.I)
_HREF_VIDEO = re.compile(r"href=[\"']([^\"']+\.(?:mp4|webm|mov|m4v)(?:\?[^\"']*)?)[\"']", re.I)


def _abs(base: str, url: str) -> str:
    url = (url or "").strip()
    if not url or url.startswith("data:") or url.startswith("javascript:"):
        return ""
    try:
        return urllib.parse.urljoin(base, url)
    except Exception:
        return ""


def _looks_image(url: str) -> bool:
    path = url.lower().split("?")[0]
    if path.endswith(IMAGE_EXT):
        return True
    return any(k in path for k in ("/image", "/photo", "/media/", "/uploads/", "/img/"))


def gallery(html: str, base: str, limit: int = 6) -> list[str]:
    """Every picture the page shows for the item: the main one first, then the gallery."""
    out: list[str] = []
    metas = [(m.group(1).lower(), m.group(2)) for m in _META.finditer(html)]
    metas += [(m.group(2).lower(), m.group(1)) for m in _META_R.finditer(html)]
    for key, value in metas:
        if "image" in key:
            u = _abs(base, value)
            if u and u not in out:
                out.append(u)
    for m in _IMG_SRC.finditer(html):
        u = _abs(base, m.group(1))
        if u and u not in out and _looks_image(u):
            out.append(u)
    return out[:limit]


def videos(html: str, base: str, limit: int = 4) -> list[str]:
    """Direct video files and embed players only. No page links, no guesses."""
    out: list[str] = []

    def add(u: str) -> None:
        if u and u not in out:
            out.append(u)

    for m in _VIDEO_TAG.finditer(html):
        u = _abs(base, m.group(1))
        if u and u.lower().split("?")[0].endswith(VIDEO_EXT):
            add(u)
    for m in _HREF_VIDEO.finditer(html):
        add(_abs(base, m.group(1)))
    for m in _IFRAME.finditer(html):
        u = _abs(base, m.group(1))
        if u and any(h in u for h in EMBED_HOSTS):
            add(u)
    for key, value in [(m.group(1).lower(), m.group(2)) for m in _META.finditer(html)]:
        if "video" in key or key == "twitter:player":
            u = _abs(base, value)
            if u and (u.lower().split("?")[0].endswith(VIDEO_EXT) or any(h in u for h in EMBED_HOSTS)):
                add(u)
    return out[:limit]


def has_image_field(html: str) -> bool:
    """Did the page offer an image field at all, even an empty one?"""
    if not html:
        return False
    if _IMG_TAG.search(html):
        return True
    return any("image" in m.group(1).lower() for m in _META.finditer(html))


def has_video_field(html: str) -> bool:
    """Did the page offer a video field at all? A generic iframe does not count."""
    if not html:
        return False
    if _VIDEO_TAG_HINT.search(html):
        return True
    return any("video" in m.group(1).lower() or m.group(1).lower() == "twitter:player"
               for m in _META.finditer(html))


def say_missing(rows: list[dict]) -> list[dict]:
    """Blank when there was nothing to look for; the label only when we looked and found nothing."""
    for row in rows:
        if not str(row.get("image") or "").strip():
            row["image"] = NO_IMAGE if row.pop("_image_field", False) else ""
        else:
            row.pop("_image_field", None)
        if not str(row.get("video") or "").strip():
            row["video"] = NO_VIDEO if row.pop("_video_field", False) else ""
        else:
            row.pop("_video_field", None)
    return rows
