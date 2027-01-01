"""Read a page once so he can mark the fields, then apply the same recipe every time."""
from __future__ import annotations

import re
import urllib.parse

from bs4 import BeautifulSoup, Tag

PRICE_HINT = re.compile(r"(?:EGP|E£|USD|SAR|AED|\$|€|£)\s?\d", re.I)


def _seg(tag: Tag) -> str:
    name = tag.name or "div"
    classes = [c for c in (tag.get("class") or []) if re.fullmatch(r"[A-Za-z0-9_-]+", c)]
    if classes:
        return f"{name}.{classes[0]}"
    parent = tag.parent
    if parent is not None:
        same = parent.find_all(name, recursive=False)
        if len(same) > 1:
            return f"{name}:nth-of-type({same.index(tag) + 1})"
    return name


def selector(tag: Tag) -> str:
    parts, node = [], tag
    while node is not None and getattr(node, "name", None) not in (None, "[document]", "html", "body"):
        parts.append(_seg(node))
        node = node.parent
    return " > ".join(reversed(parts))


def _relative(item: Tag, el: Tag) -> str:
    parts, node = [], el
    while node is not None and node is not item:
        parts.append(_seg(node))
        node = node.parent
    return " ".join(reversed(parts)) or _seg(el)


def containers(soup: BeautifulSoup, limit: int = 5) -> list[dict]:
    """The repeating block on the page: the thing that looks like one row of the table."""
    found = []
    for el in soup.find_all(True):
        kids = el.find_all(recursive=False)
        if len(kids) < 3:
            continue
        signature = {(k.name, tuple(k.get("class") or [])) for k in kids}
        if len(signature) != 1:
            continue
        first = kids[0]
        # a row of a real listing carries a picture or a price; a menu of links does not
        score = len(kids)
        if first.find("img") is not None:
            score *= 3
        if PRICE_HINT.search(first.get_text(" ", strip=True) or ""):
            score *= 2
        if first.find("a", href=True) is not None:
            score *= 1.5
        found.append((score, len(kids), el, first))
    found.sort(key=lambda x: -x[0])
    out, seen = [], set()
    for _score, count, parent, first in found[:limit]:
        sel = selector(parent)
        if not sel or sel in seen:
            continue
        seen.add(sel)
        out.append({"selector": f"{sel} > {_seg(first)}", "count": count, "first": first})
    return out


def guess_fields(item: Tag, base: str) -> list[dict]:
    """A first guess he can rename: name, price, image, link, description."""
    out: list[dict] = []
    used: set[str] = set()

    def add(key: str, el: Tag, kind: str, sample: str) -> None:
        if key in used or not sample:
            return
        used.add(key)
        out.append({"key": key, "selector": _relative(item, el), "kind": kind, "sample": sample[:140]})

    img = item.find("img")
    if img is not None and (img.get("src") or img.get("data-src")):
        src = img.get("src") or img.get("data-src")
        add("image", img, "attr:src", urllib.parse.urljoin(base, str(src)))

    link = item.find("a", href=True)
    if link is not None:
        add("link", link, "attr:href", urllib.parse.urljoin(base, str(link.get("href"))))

    for tag_name in ("h1", "h2", "h3", "h4", "h5", "strong", "b"):
        heading = item.find(tag_name)
        if heading is not None and heading.get_text(strip=True):
            add("name", heading, "text", heading.get_text(" ", strip=True))
            break
    if "name" not in used:
        a = item.find("a", href=True)
        if a is not None and a.get_text(strip=True):
            add("name", a, "text", a.get_text(" ", strip=True))

    for text in item.find_all(string=PRICE_HINT):
        parent = text.parent
        if isinstance(parent, Tag):
            add("price", parent, "text", parent.get_text(" ", strip=True))
            break

    para = item.find("p")
    if para is not None and para.get_text(strip=True):
        add("description", para, "text", para.get_text(" ", strip=True))
    return out[:8]


def read(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    found = containers(soup)
    if not found:
        return {"url": url, "items": 0, "container": "", "fields": [],
                "note": "No repeating block found on this page. It may build itself with JavaScript."}
    best = found[0]
    return {
        "url": url,
        "items": best["count"],
        "container": best["selector"],
        "fields": guess_fields(best["first"], url),
        "alternatives": [{"selector": c["selector"], "count": c["count"]} for c in found[1:]],
    }


def detail_fields(html: str, base: str) -> dict:
    """What one item's own page adds: description, price, pictures, video."""
    from . import media

    soup = BeautifulSoup(html, "lxml")
    out: dict = {}
    for name in ("og:description", "description", "twitter:description"):
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag is not None and tag.get("content"):
            out["description"] = str(tag["content"]).strip()[:600]
            break
    if "description" not in out:
        para = soup.find("p")
        if para is not None and len(para.get_text(strip=True)) > 40:
            out["description"] = para.get_text(" ", strip=True)[:600]
    price = PRICE_HINT.search(soup.get_text(" ", strip=True)[:4000] or "")
    if price:
        start = max(0, price.start() - 4)
        out["price"] = soup.get_text(" ", strip=True)[start:price.end() + 12].strip()
    text = out.get("description")
    if text:
        half = len(text) // 2
        if half > 30 and text[:half].strip() == text[half:].strip():
            text = text[:half].strip()
        head = text[:120]
        repeat = text.find(head, 120) if head else -1
        if repeat > 0:
            text = text[:repeat].strip()
        out["description"] = text[:600]
    pics = media.gallery(html, base)
    if pics:
        out["image"] = pics[0]
        out["gallery"] = ", ".join(pics)
    vids = media.videos(html, base)
    if vids:
        out["video"] = ", ".join(vids)
    return out


def extract(html: str, base: str, fields: dict) -> list[dict]:
    """Apply the recipe exactly. No guessing, no fallback."""
    soup = BeautifulSoup(html, "lxml")
    container = fields.get("__container") or ""
    items = soup.select(container) if container else [soup]
    rows: list[dict] = []
    for item in items:
        row: dict = {}
        for key, spec in fields.items():
            if key.startswith("__"):
                continue
            if isinstance(spec, str):
                spec = {"selector": spec, "kind": "text"}
            el = item.select_one(spec.get("selector") or "")
            if el is None:
                continue
            kind = spec.get("kind") or "text"
            if kind == "attr:href":
                value = el.get("href") or ""
            elif kind == "attr:src":
                value = el.get("src") or el.get("data-src") or ""
            else:
                value = el.get_text(" ", strip=True)
            value = str(value).strip()
            if not value:
                continue
            if kind.startswith("attr:"):
                value = urllib.parse.urljoin(base, value)
            row[key] = value
        if row:
            rows.append(row)
    return rows
