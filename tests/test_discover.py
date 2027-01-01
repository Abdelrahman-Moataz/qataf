"""Next-page detection: the page must say so, not the footer. No network."""
from qataf.discover import next_page

BOOKS = """
<html><body>
<ul class="pager">
  <li class="previous"><a href="catalogue/page-1.html">previous</a></li>
  <li class="next"><a href="catalogue/page-2.html">next</a></li>
</ul>
</body></html>
"""

JUMIA_FOOTER = """
<html><body>
<footer>
  <a href="/sp-privacy/">Privacy</a>
  <a href="/help/">Help</a>
  <a href="/about-us/">About us</a>
  <a href="/sp-terms/">Terms and conditions</a>
  <a href="/sp-privacy/">next</a>
</footer>
</body></html>
"""

NUMBERED = """
<html><body>
<nav aria-label="Pagination">
  <ul>
    <li><a href="?page=1">1</a></li>
    <li><a href="?page=2">2</a></li>
    <li><a href="?page=3">3</a></li>
  </ul>
</nav>
</body></html>
"""

ARIA_CURRENT = """
<html><body>
<nav class="pagination">
  <a href="?page=1">1</a>
  <span aria-current="page">2</span>
  <a href="?page=3">3</a>
</nav>
</body></html>
"""

REL_NEXT = '<html><head><link rel="next" href="/page/2"></head><body></body></html>'

REL_NEXT_JUNK = '<html><body><a rel="next" href="/terms">next</a></body></html>'

REL_NEXT_OTHER_HOST = '<html><body><a rel="next" href="https://evil.example/page/2">next</a></body></html>'

PLAIN_PAGE = """
<html><body><h1>One page, no pagination</h1><a href="/privacy">Privacy</a>
<a href="/contact">Contact</a></body></html>
"""

STUCK_ON_ONE = """
<html><body><nav aria-label="pagination"><a href="?page=1">1</a></nav></body></html>
"""


def test_rel_next_in_the_head_is_used():
    assert next_page(REL_NEXT, "https://shop.example/page/1") == "https://shop.example/page/2"


def test_a_pager_block_works_without_rel_next():
    # books.toscrape has no rel=next: it is a <ul class="pager"> with a "next" link
    assert next_page(BOOKS, "https://books.toscrape.com/") == \
        "https://books.toscrape.com/catalogue/page-2.html"


def test_a_footer_legal_link_is_never_the_next_page():
    assert next_page(JUMIA_FOOTER, "https://www.jumia.com.eg/") is None


def test_numbered_pagination_moves_one_forward():
    assert next_page(NUMBERED, "https://shop.example/items?page=1") == \
        "https://shop.example/items?page=2"


def test_aria_current_picks_the_following_number():
    assert next_page(ARIA_CURRENT, "https://shop.example/items?page=2") == \
        "https://shop.example/items?page=3"


def test_rel_next_pointing_at_terms_is_rejected():
    assert next_page(REL_NEXT_JUNK, "https://shop.example/items") is None


def test_rel_next_on_another_host_is_rejected():
    assert next_page(REL_NEXT_OTHER_HOST, "https://shop.example/items") is None


def test_a_page_with_no_pagination_stops():
    assert next_page(PLAIN_PAGE, "https://news.example/") is None


def test_a_number_that_does_not_move_forward_is_not_followed():
    assert next_page(STUCK_ON_ONE, "https://shop.example/items?page=1") is None
