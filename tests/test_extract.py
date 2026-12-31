"""Smoke tests for the extractors. No network: fixtures are inline."""
from qataf.extract import dedupe, extract, order_columns

CARDS = """
<html><body><ul class="grid">
""" + "".join(
    f'<li class="card"><h3><a href="/r/{i}" title="Place number {i}">Place number {i}</a></h3>'
    f'<span class="price">EGP {100+i},00</span><span class="rate">4.{i} out of 5</span>'
    f'<p>Small description of the place number {i} that is long enough to be picked up.</p>'
    f'<img src="/img/{i}.jpg"></li>'
    for i in range(6)
) + "</ul></body></html>"

JSONLD = """
<html><head><script type="application/ld+json">
{"@context":"https://schema.org","@type":"Restaurant","name":"Zoba",
 "telephone":"+20 100 000 0000","servesCuisine":"Egyptian",
 "address":{"streetAddress":"12 Road 9","addressLocality":"Maadi"},
 "aggregateRating":{"ratingValue":"4.6","reviewCount":"812"},
 "url":"https://example.com/zoba","image":"https://example.com/zoba.jpg"}
</script></head><body><h1>Zoba</h1></body></html>
"""


def test_cards():
    page = extract(CARDS, "https://example.com/list")
    assert page["strategy"] == "cards"
    assert len(page["rows"]) == 6
    first = page["rows"][0]
    assert first["name"] == "Place number 0"
    assert first["link"] == "https://example.com/r/0"
    assert first["price"].startswith("EGP")
    assert first["rating"] == "4.0"


def test_jsonld():
    page = extract(JSONLD, "https://example.com/zoba")
    row = page["rows"][0]
    assert page["strategy"] == "json-ld"
    assert row["name"] == "Zoba"
    assert row["rating"] == "4.6"
    assert row["address"] == "12 Road 9، Maadi"
    assert row["category"] == "Egyptian"


def test_dedupe_and_columns():
    rows = dedupe([{"name": "A"}, {"name": "a"}, {"name": "B"}])
    assert len(rows) == 2
    cols = order_columns([{"link": "x", "name": "A", "price": "1"}])
    assert cols[:2] == ["name", "price"]
