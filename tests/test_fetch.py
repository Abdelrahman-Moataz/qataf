"""Smoke tests for the fetch layer's decisions. No network."""
from qataf import fetch


def _res(status=200, html="x" * 4000, error=""):
    return {"url": "https://example.com/", "status": status, "html": html, "error": error, "via": "plain"}


def test_a_clean_page_is_not_escalated():
    assert fetch.turned_away(_res()) is False


def test_a_403_is_escalated():
    assert fetch.turned_away(_res(status=403, html="", error="HTTP 403")) is True


def test_a_429_and_a_500_are_escalated():
    assert fetch.turned_away(_res(status=429, error="HTTP 429")) is True
    assert fetch.turned_away(_res(status=502, error="HTTP 502")) is True


def test_a_tiny_page_is_escalated():
    assert fetch.turned_away(_res(status=200, html="<html></html>")) is True


def test_a_browser_check_shell_is_escalated():
    shell = "<html><body>" + "checking your browser" + " " * 3000 + "</body></html>"
    assert fetch.turned_away(_res(status=200, html=shell)) is True


def test_a_network_error_is_escalated():
    assert fetch.turned_away(_res(status=0, html="", error="ReadTimeout: timed out")) is True


def test_a_bigger_answer_wins_and_a_broken_one_does_not():
    cur = _res(status=403, html="", error="HTTP 403")
    big = {"url": "https://example.com/", "status": 200, "html": "y" * 9000, "error": "", "via": "scrapling"}
    small = {"url": "https://example.com/", "status": 200, "html": "y" * 10, "error": "", "via": "scrapling"}
    broken = {"url": "https://example.com/", "status": 0, "html": "", "error": "Timeout", "via": "scrapling"}
    assert fetch.better(big, cur) is True
    assert fetch.better(small, _res(html="z" * 4000)) is False
    assert fetch.better(broken, cur) is False


def test_scrapling_is_optional_and_says_so():
    # either it imports (then a version string) or the note explains why not
    note = fetch.scrapling_note()
    assert note.startswith("Scrapling")
    if not fetch.scrapling_ready():
        assert "not available" in note


def test_firecrawl_is_the_third_tier_and_can_be_switched_off():
    import os

    before = os.environ.get("USE_FIRECRAWL")
    try:
        os.environ["USE_FIRECRAWL"] = "1"
        assert fetch.firecrawl_note().startswith("Firecrawl")
        os.environ["USE_FIRECRAWL"] = "0"
        assert fetch.firecrawl_ready() is False
        assert "off" in fetch.firecrawl_note()
    finally:
        if before is None:
            os.environ.pop("USE_FIRECRAWL", None)
        else:
            os.environ["USE_FIRECRAWL"] = before
