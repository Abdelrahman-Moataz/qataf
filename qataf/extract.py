"""Extraction: JSON-LD -> tables -> repeated cards -> plain text (+ optional LLM)."""
from __future__ import annotations

import json
import re
import urllib.parse

from bs4 import BeautifulSoup, Tag

PRICE_RE = re.compile(
    r"(?:EGP|E£|USD|SAR|AED|\$|€|£|ج\.م|جنيه|ريال|درهم)\s?([\d][\d,.]*)", re.I
)
RATING_RE = re.compile(r"(\d(?:[.,]\d)?)\s*(?:/|out of|من)\s*5", re.I)
PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{7,17}\d)")

FIELD_ORDER = [
    "name", "name_en", "category", "area", "address", "phone", "rating", "reviews",
    "price", "hours", "description", "website", "link", "image", "gallery", "video",
    "lat", "lon",
]

LABELS = {
    "name": "Name", "name_en": "Name (English)", "category": "Category",
    "area": "Area", "address": "Address",
    "phone": "Phone", "rating": "Rating", "reviews": "Reviews",
    "price": "Price", "hours": "Hours", "description": "Description",
    "link": "Link", "image": "Image", "gallery": "Gallery", "video": "Video",
    "source_page": "Source page",
    "website": "Website", "lat": "Latitude", "lon": "Longitude",
}


def _abs(base: str, href: str) -> str:
    try:
        return urllib.parse.urljoin(base, href)
    except Exception:
        return href


def _flat_address(node) -> str:
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, list):
        return "، ".join(x for x in (_flat_address(n) for n in node) if x)
    if isinstance(node, dict):
        parts = [node.get(k) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode")]
        return "، ".join(str(p).strip() for p in parts if p)
    return ""


def _jsonld_objects(soup: BeautifulSoup) -> list[dict]:
    found: list[dict] = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
            return
        if not isinstance(node, dict):
            return
        if "@graph" in node:
            walk(node["@graph"])
        types = node.get("@type")
        types = types if isinstance(types, list) else [types] if types else []
        wanted = {
            "restaurant", "localbusiness", "product", "itemlist", "hotel", "store",
            "foodestablishment", "cafeorcoffeeshop", "barorpub", "organization",
            "realestate listing", "apartment", "house", "jobposting", "event",
            "medicalclinic", "dentist", "professionalservice", "service",
        }
        if any(str(t).lower() in wanted for t in types):
            if str(types[0]).lower() == "itemlist":
                items = node.get("itemListElement") or []
                for el in items:
                    inner = el.get("item") if isinstance(el, dict) else None
                    if isinstance(inner, dict):
                        found.append(inner)
                walk(node.get("itemListElement"))
            else:
                found.append(node)

    for script in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            walk(json.loads(raw))
        except Exception:
            continue
    return found


def _from_jsonld(obj: dict, base: str) -> dict:
    row: dict = {}
    row["name"] = (obj.get("name") or "").strip()
    cuisine = obj.get("servesCuisine") or obj.get("category")
    row["category"] = cuisine if isinstance(cuisine, str) else "، ".join(cuisine or []) if isinstance(cuisine, list) else ""
    row["address"] = _flat_address(obj.get("address"))
    row["phone"] = str(obj.get("telephone") or "").strip()
    agg = obj.get("aggregateRating") or {}
    if isinstance(agg, dict):
        row["rating"] = str(agg.get("ratingValue") or "").strip()
        row["reviews"] = str(agg.get("reviewCount") or agg.get("ratingCount") or "").strip()
    offers = obj.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    if isinstance(offers, dict):
        price = offers.get("price") or offers.get("lowPrice")
        cur = offers.get("priceCurrency") or ""
        if price:
            row["price"] = f"{price} {cur}".strip()
    hours = obj.get("openingHours") or obj.get("openingHoursSpecification")
    if isinstance(hours, list):
        row["hours"] = " | ".join(str(h) for h in hours if isinstance(h, str))
    elif isinstance(hours, str):
        row["hours"] = hours
    row["description"] = re.sub(r"\s+", " ", str(obj.get("description") or ""))[:400]
    url = obj.get("url")
    row["link"] = _abs(base, url) if isinstance(url, str) else ""
    img = obj.get("image")
    if isinstance(img, dict):
        img = img.get("url")
    if isinstance(img, list):
        img = img[0] if img else ""
    if "image" in obj:
        row["_image_field"] = True
    if "video" in obj:
        row["_video_field"] = True
    if isinstance(img, str) and img.strip():
        row["image"] = _abs(base, img)  # an empty image field stays empty on purpose
    return {k: v for k, v in row.items() if v}


def _from_tables(soup: BeautifulSoup) -> list[dict]:
    best: list[dict] = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 4:
            continue
        header_cells = rows[0].find_all(["th", "td"])
        header = [c.get_text(" ", strip=True) for c in header_cells]
        if len(header) < 2 or not any(header):
            continue
        out = []
        for tr in rows[1:]:
            cells = tr.find_all(["td", "th"])
            if len(cells) < 2:
                continue
            rec = {}
            for i, cell in enumerate(cells[: len(header)]):
                key = header[i] or f"col{i+1}"
                rec[key] = cell.get_text(" ", strip=True)
            if any(rec.values()):
                out.append(rec)
        if len(out) > len(best):
            best = out
    return best


def _signature(tag: Tag) -> tuple:
    classes = tag.get("class") or []
    return (tag.name, tuple(sorted(classes[:3])))


def _card_row(card: Tag, base: str) -> dict:
    row: dict = {}
    heading = card.find(["h1", "h2", "h3", "h4", "h5"])
    links = [a for a in card.find_all("a", href=True)]
    title = ""
    if heading:
        title = heading.get_text(" ", strip=True)
        # a truncated heading often has the full text in title=""
        if title.endswith(("...", "…")) and heading.get("title"):
            title = heading["title"].strip()
    if (not title or title.endswith(("...", "…"))) and links:
        cand = max((a.get("title") or a.get_text(" ", strip=True) for a in links), key=len, default="")
        if len(cand) > len(title):
            title = cand.strip()
    row["name"] = title[:180]
    if links:
        row["link"] = _abs(base, links[0]["href"])
    text = card.get_text(" ", strip=True)
    price = PRICE_RE.search(text)
    if price:
        row["price"] = price.group(0).strip()
    rating = RATING_RE.search(text)
    if rating:
        row["rating"] = rating.group(1).replace(",", ".")
    phone = PHONE_RE.search(text)
    if phone and len(re.sub(r"\D", "", phone.group(0))) >= 8:
        row["phone"] = phone.group(0).strip()
    img = card.find("img")
    if img is not None:
        # the card carries an image field: if no usable address comes out of it,
        # the row will say "no image found" rather than stay blank
        row["_image_field"] = True
        src = img.get("src") or img.get("data-src") or img.get("data-lazy-src")
        if src:
            row["image"] = _abs(base, src)
    if card.find(["video", "source"]) is not None:
        row["_video_field"] = True
    desc = ""
    for p in card.find_all("p"):
        t = p.get_text(" ", strip=True)
        if len(t) > 40:
            desc = t
            break
    if desc:
        row["description"] = desc[:400]
    return {k: v for k, v in row.items() if v}


def _from_cards(soup: BeautifulSoup, base: str) -> list[dict]:
    counts: dict[tuple, list[Tag]] = {}
    for tag in soup.find_all(["li", "article", "div", "section"]):
        if not isinstance(tag, Tag):
            continue
        sig = _signature(tag)
        if sig[1] == () and tag.name == "div":
            continue  # bare divs repeat everywhere and mean nothing
        counts.setdefault(sig, []).append(tag)
    best_rows: list[dict] = []
    for sig, tags in counts.items():
        if len(tags) < 4:
            continue
        # cards should be siblings-ish and not contain each other
        lengths = [len(t.get_text(" ", strip=True)) for t in tags]
        if sum(lengths) / len(lengths) < 25:
            continue
        if sum(lengths) / len(lengths) > 900:
            continue
        rows = []
        for t in tags[:120]:
            r = _card_row(t, base)
            if r.get("name") and len(r["name"]) > 2:
                rows.append(r)
        # dedupe on name
        seen, uniq = set(), []
        for r in rows:
            k = r["name"].lower()
            if k in seen:
                continue
            seen.add(k)
            uniq.append(r)
        if len(uniq) > len(best_rows):
            best_rows = uniq
    return best_rows


def _links_fallback(soup: BeautifulSoup, base: str) -> list[dict]:
    seen, rows = set(), []
    for a in soup.find_all("a", href=True):
        text = a.get_text(" ", strip=True)
        if len(text) < 12 or len(text) > 160:
            continue
        href = _abs(base, a["href"])
        if href.rstrip("/") == base.rstrip("/"):
            continue
        if text.lower() in seen:
            continue
        seen.add(text.lower())
        rows.append({"name": text, "link": href})
    return rows[:60]


def page_text(soup: BeautifulSoup, limit: int = 12000) -> str:
    for bad in soup(["script", "style", "noscript", "svg"]):
        bad.decompose()
    text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
    return text[:limit]


def extract(html: str, url: str) -> dict:
    """Returns {rows, strategy, text} for one page."""
    soup = BeautifulSoup(html, "lxml")
    base = url

    objects = _jsonld_objects(soup)
    rows = []
    for obj in objects:
        r = _from_jsonld(obj, base)
        if r.get("name"):
            rows.append(r)
    if len(rows) >= 2:
        return {"rows": rows, "strategy": "json-ld", "text": ""}

    cards = _from_cards(soup, base)
    if len(cards) >= 3:
        return {"rows": cards, "strategy": "cards", "text": ""}

    tables = _from_tables(soup)
    if len(tables) >= 3:
        return {"rows": tables, "strategy": "table", "text": ""}

    if rows:
        return {"rows": rows, "strategy": "json-ld", "text": ""}

    links = _links_fallback(soup, base)
    if len(links) >= 5:
        return {"rows": links, "strategy": "links", "text": ""}

    return {"rows": [], "strategy": "none", "text": page_text(soup)}


def order_columns(rows: list[dict], wanted: list[str] | None = None) -> list[str]:
    present = []
    for row in rows:
        for key in row:
            if key not in present:
                present.append(key)
    if wanted:
        named = [w for w in wanted if w in present]
        if named:
            extra = [p for p in present if p not in named]
            return named + extra
    ordered = [f for f in FIELD_ORDER if f in present]
    return ordered + [p for p in present if p not in ordered]


def dedupe(rows: list[dict], key: str = "name") -> list[dict]:
    seen, out = set(), []
    for row in rows:
        k = str(row.get(key) or row.get("link") or "").strip().lower()
        if not k:
            continue
        if k in seen:
            continue
        seen.add(k)
        out.append(row)
    return out
