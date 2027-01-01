"""Blank versus "no image found": blank means nothing to look for. No network."""
from bs4 import BeautifulSoup

from qataf import media
from qataf.extract import _card_row, extract


def _card(inner: str) -> dict:
    html = (f'<li class="card"><h3><a href="/p/1">Item number one</a></h3>'
            f'<span class="price">EGP 100</span>{inner}</li>')
    return _card_row(BeautifulSoup(html, "lxml").find("li"), "https://shop.example/")


def test_a_card_with_an_empty_image_src_says_no_image_found():
    rows = media.say_missing([_card('<img src="" alt="">')])
    assert rows[0]["image"] == media.NO_IMAGE


def test_a_card_with_no_image_at_all_stays_blank():
    rows = media.say_missing([_card("")])
    assert rows[0]["image"] == ""


def test_a_card_with_a_real_picture_keeps_it():
    rows = media.say_missing([_card('<img src="/img/1.jpg">')])
    assert rows[0]["image"] == "https://shop.example/img/1.jpg"


def test_json_ld_with_an_empty_image_field_says_no_image_found():
    html = ('<html><head><script type="application/ld+json">'
            '{"@type":"Product","name":"Kettle","image":""}</script></head><body></body></html>')
    rows = media.say_missing(extract(html, "https://shop.example/kettle")["rows"])
    assert rows and rows[0]["image"] == media.NO_IMAGE


def test_json_ld_without_an_image_field_stays_blank():
    html = ('<html><head><script type="application/ld+json">'
            '{"@type":"Product","name":"Kettle"}</script></head><body></body></html>')
    rows = media.say_missing(extract(html, "https://shop.example/kettle")["rows"])
    assert rows and rows[0]["image"] == ""


def test_the_note_itself_never_reaches_the_row():
    rows = media.say_missing([_card('<img src="">')])
    assert all(not any(k.startswith("_") for k in r) for r in rows)


def test_page_level_fields():
    assert media.has_image_field('<html><body><img src="x"></body></html>') is True
    assert media.has_image_field('<html><body><p>no pictures</p></body></html>') is False
    assert media.has_video_field('<video src="a.mp4"></video>') is True
    assert media.has_video_field('<html><body><p>text only</p></body></html>') is False
    # a generic iframe is not a video field
    assert media.has_video_field('<iframe src="https://ads.example/frame"></iframe>') is False
