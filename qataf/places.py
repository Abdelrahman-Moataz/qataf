"""Place lookups from OpenStreetMap: free, no key, structured data already.

"مطاعم في القاهرة" does not need a search engine or a scraper: the category and
the city are enough to ask OSM for real rows (name, address, phone, website,
hours, coordinates). Data © OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import os
import re
import urllib.parse

import httpx

UA = os.environ.get("OSM_USER_AGENT", "Qataf/0.1 (personal data tool)")
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = "https://overpass-api.de/api/interpreter"
ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"

# category keywords -> (osm filters, arabic label, english label)
CATEGORIES: list[tuple[tuple[str, ...], list[str], str, str]] = [
    (("مطاعم", "مطعم", "restaurant", "restaurants", "اكل", "أكل", "food"),
     ['["amenity"="restaurant"]', '["amenity"="fast_food"]'], "مطاعم", "restaurants"),
    (("كافيهات", "كافيه", "قهوة", "قهاوي", "cafe", "cafes", "coffee"), ['["amenity"="cafe"]'], "كافيهات", "cafes"),
    (("فنادق", "فندق", "hotel", "hotels"), ['["tourism"="hotel"]', '["tourism"="guest_house"]'], "فنادق", "hotels"),
    (("صيدليات", "صيدلية", "pharmacy", "pharmacies"), ['["amenity"="pharmacy"]'], "صيدليات", "pharmacies"),
    (("جيم", "جيمات", "نادي رياضي", "جيم رياضة", "gym", "gyms", "fitness"),
     ['["leisure"="fitness_centre"]'], "جيم", "gyms"),
    (("سوبر ماركت", "سوبرماركت", "supermarket", "بقالة"), ['["shop"="supermarket"]', '["shop"="convenience"]'], "سوبر ماركت", "supermarkets"),
    (("مخابز", "مخبز", "فرن", "bakery", "bakeries"), ['["shop"="bakery"]'], "مخابز", "bakeries"),
    (("بارات", "بار", "bar", "bars", "pub"), ['["amenity"="bar"]', '["amenity"="pub"]'], "بارات", "bars"),
    (("مستشفيات", "مستشفى", "hospital", "hospitals"), ['["amenity"="hospital"]'], "مستشفيات", "hospitals"),
    (("عيادات", "عيادة", "clinic", "clinics", "doctors"), ['["amenity"="clinic"]', '["amenity"="doctors"]'], "عيادات", "clinics"),
    (("أسنان", "اسنان", "dental", "dentist", "dentists"), ['["amenity"="dentist"]'], "أسنان", "dentists"),
    (("مدارس", "مدرسة", "school", "schools"), ['["amenity"="school"]'], "مدارس", "schools"),
    (("جامعات", "جامعة", "university", "universities"), ['["amenity"="university"]'], "جامعات", "universities"),
    (("كوركينج", "coworking"), ['["office"="coworking"]', '["amenity"="coworking_space"]'], "كوركينج", "coworking spaces"),
    (("حلاق", "حلاقين", "barber", "barbers", "hairdresser"), ['["shop"="hairdresser"]'], "حلاقين", "barbers"),
    (("ملابس", "clothes", "clothing"), ['["shop"="clothes"]'], "ملابس", "clothing shops"),
    (("إلكترونيات", "الكترونيات", "electronics"), ['["shop"="electronics"]'], "إلكترونيات", "electronics shops"),
    (("بنوك", "بنك", "bank", "banks"), ['["amenity"="bank"]'], "بنوك", "banks"),
    (("محطات وقود", "بنزين", "fuel", "petrol", "gas station"), ['["amenity"="fuel"]'], "محطات وقود", "fuel stations"),
    (("مواقف", "باركينج", "parking"), ['["amenity"="parking"]'], "مواقف", "parking"),
    (("مغاسل", "مغسلة", "laundry", "dry cleaning"), ['["shop"="laundry"]', '["shop"="dry_cleaning"]'], "مغاسل", "laundries"),
    (("مكتبات", "مكتبة", "bookshop", "bookstore", "books"), ['["shop"="books"]'], "مكتبات", "bookshops"),
    (("أثاث", "اثاث", "furniture"), ['["shop"="furniture"]'], "أثاث", "furniture shops"),
    (("متاحف", "متحف", "museum", "museums"), ['["tourism"="museum"]'], "متاحف", "museums"),
    (("سينما", "سينمات", "cinema", "cinemas"), ['["amenity"="cinema"]'], "سينما", "cinemas"),
    (("صيدلية بيطرية", "بيطري", "vet", "veterinary"), ['["amenity"="veterinary"]'], "بيطري", "vets"),
]

STOPWORDS = (
    "أفضل", "افضل", "أحلى", "احلى", "أشهر", "اشهر", "كل", "جميع", "قائمة", "لستة",
    "best", "top", "all", "list", "of", "the", "good", "cheap",
)
PREPS = ("قريب من", "قريبة من", "جنب", "في", "فى", "بـ", "ب", "near", "in", "around", "at", "inside")


def detect(query: str) -> dict | None:
    """Return {filters, label_ar, label_en, place} when the query names a known category."""
    low = query.lower()
    for keywords, filters, label_ar, label_en in CATEGORIES:
        hit = next((k for k in keywords if k in low), None)
        if not hit:
            continue
        rest = low.replace(hit, " ")
        for stop in STOPWORDS:
            rest = re.sub(rf"(?<!\w){re.escape(stop)}(?!\w)", " ", rest)
        for prep in PREPS:
            rest = re.sub(rf"(?<!\w){re.escape(prep)}(?!\w)", "|", rest)
        place = rest.split("|")[-1] if "|" in rest else rest
        place = re.sub(r"[^\w\s\u0600-\u06FF-]", " ", place)
        place = re.sub(r"\s+", " ", place).strip()
        # keep the original casing of the place by slicing the raw query
        if place:
            idx = query.lower().find(place.split()[0])
            if idx >= 0:
                place = query[idx:idx + len(place)].strip()
        return {"filters": filters, "label_ar": label_ar, "label_en": label_en, "place": place}
    return None


async def geocode(client: httpx.AsyncClient, place: str) -> dict | None:
    try:
        resp = await client.get(
            NOMINATIM,
            params={"q": place, "format": "json", "limit": 1},
            headers={"User-Agent": UA},
            timeout=20,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if not data:
            return None
        item = data[0]
        south, north, west, east = (float(x) for x in item["boundingbox"])
        return {
            "name": item.get("name") or place,
            "display_name": item.get("display_name", ""),
            "bbox": (south, west, north, east),
            "lat": float(item["lat"]),
            "lon": float(item["lon"]),
        }
    except Exception:
        return None


def _addr(tags: dict) -> str:
    parts = [
        " ".join(x for x in (tags.get("addr:street"), tags.get("addr:housenumber")) if x),
        tags.get("addr:district") or tags.get("addr:suburb") or tags.get("addr:neighbourhood"),
        tags.get("addr:city"),
    ]
    return ", ".join(p for p in parts if p)


def _row(el: dict, label_ar: str) -> dict:
    tags = el.get("tags") or {}
    name_ar = tags.get("name:ar") or ""
    name = name_ar or tags.get("name:en") or tags.get("name") or ""
    cuisine = tags.get("cuisine") or ""
    row = {
        "name": name,
        "category": (cuisine.replace(";", "، ") if cuisine else label_ar),
        "address": _addr(tags),
        "phone": tags.get("phone") or tags.get("contact:phone") or tags.get("mobile") or "",
        "hours": tags.get("opening_hours") or "",
        "website": tags.get("website") or tags.get("contact:website") or "",
        "lat": el.get("lat") or (el.get("center") or {}).get("lat") or "",
        "lon": el.get("lon") or (el.get("center") or {}).get("lon") or "",
        "link": f"https://www.openstreetmap.org/{el.get('type')}/{el.get('id')}",
        "source_page": "OpenStreetMap",
    }
    if tags.get("name") and tags.get("name") != name:
        row["name_en"] = tags.get("name:en") or tags.get("name")
    return {k: v for k, v in row.items() if v not in ("", None)}


async def lookup(client: httpx.AsyncClient, query: str, limit: int = 200, log=None) -> dict | None:
    """Phrase -> rows straight from OSM, or None when the phrase is not a place query."""
    found = detect(query)
    if not found:
        return None
    if not found["place"]:
        return None
    if log:
        log(f"Place question: {found['label_en']} in {found['place']}")
    place = await geocode(client, found["place"])
    if not place:
        if log:
            log(f"Cannot find the place: {found['place']}")
        return None
    south, west, north, east = place["bbox"]
    bbox = f"{south},{west},{north},{east}"
    filters = found["filters"]
    body = "\n".join(
        f'  node{f}({bbox});\n  way{f}({bbox});' for f in filters
    )
    q = f"[out:json][timeout:30];\n(\n{body}\n);\nout center {limit};"
    try:
        resp = await client.post(OVERPASS, data={"data": q},
                                 headers={"User-Agent": UA}, timeout=60)
        if resp.status_code != 200:
            if log:
                log(f"OpenStreetMap answered {resp.status_code}")
            return None
        elements = resp.json().get("elements", [])
    except Exception as exc:  # noqa: BLE001
        if log:
            log(f"OpenStreetMap failed: {type(exc).__name__}")
        return None

    rows, seen = [], set()
    for el in elements:
        row = _row(el, found["label_en"])
        if not row.get("name"):
            continue
        key = row["name"].strip().lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    if log:
        log(f"OpenStreetMap: {len(rows)} rows from {place['display_name'][:60]}")
    return {
        "rows": rows,
        "place": place["display_name"],
        "label": found["label_en"],
        "attribution": ATTRIBUTION,
        "strategy": "osm",
    }
