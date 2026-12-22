"""Item pages, search pages, prices and block pages."""

import re

import pytest

from conftest import fixture_text
from ebay_parser import (
    ITEM_FIELDS,
    ParseError,
    block_reason,
    item_id_from_url,
    item_url,
    parse_item_page,
    parse_price,
    parse_search_page,
    parse_shipping,
    search_url,
)

ITEM = "https://www.ebay.com/itm/123456789012"


# --- Item pages ------------------------------------------------------------------


def test_item_page_reads_json_ld_and_html():
    row = parse_item_page(fixture_text("item_page.html"), ITEM)
    assert set(row) == set(ITEM_FIELDS)
    assert row["item_id"] == "123456789012"
    assert row["title"] == "Example Mechanical Keyboard, 87 Keys, Brown Switches"
    assert (row["price"], row["currency"], row["price_text"]) == (49.99, "USD", "US $49.99")
    assert row["condition"] == "New"
    assert (row["shipping_cost"], row["shipping_currency"]) == (5.99, "USD")
    assert row["shipping_text"].startswith("US $5.99 USPS Ground Advantage")
    assert (row["availability"], row["availability_text"]) == ("in_stock", "7 available")
    assert row["seller"] == "example_seller"
    assert row["source"] == "json-ld+html"


def test_item_page_without_json_ld_falls_back_to_html():
    html = re.sub(r'<script type="application/ld\+json">.*?</script>', "", fixture_text("item_page.html"), flags=re.S)
    row = parse_item_page(html, ITEM)
    assert (row["price"], row["currency"]) == (49.99, "USD")
    assert (row["shipping_cost"], row["shipping_currency"]) == (5.99, "USD")
    assert row["availability"] == "in_stock"
    assert row["source"] == "html"


def test_item_page_with_only_json_ld():
    html = fixture_text("item_page.html")
    head = html.split("<body>")[0] + "<body></body></html>"
    row = parse_item_page(head, ITEM)
    assert (row["title"], row["price"], row["condition"]) == (
        "Example Mechanical Keyboard, 87 Keys, Brown Switches", 49.99, "New")
    assert row["source"] == "json-ld"


def test_ended_listing():
    row = parse_item_page(fixture_text("item_page_ended.html"), "https://www.ebay.co.uk/itm/987654321098")
    assert row["availability"] == "ended"
    assert row["availability_text"].startswith("This listing was ended")
    assert (row["price"], row["currency"]) == (120.0, "GBP")
    assert (row["shipping_cost"], row["shipping_currency"]) == (0.0, "GBP")
    assert row["condition"] == "Pre-owned"


def test_json_ld_list_and_aggregate_offer():
    html = """<script type="application/ld+json">[{"@type":"BreadcrumbList"},
      {"@type":"Product","name":"Variant item","offers":[{"@type":"AggregateOffer",
      "lowPrice":"10.00","highPrice":"18.00","priceCurrency":"EUR",
      "availability":"https://schema.org/OutOfStock"}]}]</script>"""
    row = parse_item_page(html, "https://www.ebay.de/itm/123456789012")
    assert (row["price"], row["price_max"], row["currency"]) == (10.0, 18.0, "EUR")
    assert row["availability"] == "out_of_stock"


def test_page_without_item_data_raises():
    with pytest.raises(ParseError):
        parse_item_page("<html><body><p>Nothing here</p></body></html>", ITEM)


# --- Search pages ----------------------------------------------------------------


def test_search_page_in_s_item_markup():
    rows = parse_search_page(fixture_text("search_s_item.html"), "https://www.ebay.com/sch/i.html?_nkw=x")
    assert [r["item_id"] for r in rows] == ["111111111111", "222222222222", "333333333333"]
    first, second, third = rows
    assert first["title"] == "Example 75% Keyboard, Hot-Swap, RGB"  # no "New Listing" prefix
    assert first["url"] == "https://www.ebay.com/itm/111111111111"  # no tracking parameters
    assert (first["price"], first["currency"], first["condition"]) == (34.99, "USD", "Brand New")
    assert (first["shipping_cost"], first["shipping_currency"]) == (6.5, "USD")
    assert (second["price"], second["price_max"]) == (25.0, 40.0)
    assert (second["shipping_cost"], second["shipping_currency"]) == (0.0, "USD")
    assert third["price"] == 1049.0
    assert (third["shipping_cost"], third["shipping_text"]) == (None, "Shipping not specified")
    assert all(r["source"] == "search" for r in rows)


def test_search_page_in_s_card_markup():
    rows = parse_search_page(fixture_text("search_s_card.html"), "https://www.ebay.com/sch/i.html?_nkw=x")
    assert [r["item_id"] for r in rows] == ["444444444444", "555555555555"]
    assert rows[0]["title"] == "Example Wireless Mechanical Keyboard"
    assert (rows[0]["price"], rows[0]["shipping_cost"], rows[0]["condition"]) == (59.99, 4.25, "Brand New")
    assert rows[0]["shipping_text"] == "+$4.25 delivery"
    assert (rows[1]["price"], rows[1]["shipping_cost"]) == (18.5, 0.0)


def test_search_limit():
    rows = parse_search_page(fixture_text("search_s_item.html"), "https://www.ebay.com/", limit=2)
    assert len(rows) == 2


def test_search_page_with_no_cards():
    assert parse_search_page("<html><body></body></html>", "https://www.ebay.com/") == []


# --- Prices ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, value, currency, max_value",
    [
        ("US $49.99", 49.99, "USD", None),
        ("$1,299.00", 1299.0, "USD", None),
        ("EUR 12,50", 12.5, "EUR", None),
        ("EUR 1.299,00", 1299.0, "EUR", None),
        ("£8.00", 8.0, "GBP", None),
        ("GBP 120.00", 120.0, "GBP", None),
        ("C $20.00", 20.0, "CAD", None),
        ("AU $35.50", 35.5, "AUD", None),
        ("$10.00 to $20.00", 10.0, "USD", 20.0),
        ("", None, None, None),
        (None, None, None, None),
    ],
)
def test_parse_price(text, value, currency, max_value):
    price = parse_price(text)
    assert (price.value, price.currency, price.max_value) == (value, currency, max_value)


@pytest.mark.parametrize(
    "text, cost, currency",
    [
        ("+$5.99 shipping", 5.99, "USD"),
        ("Free shipping", 0.0, None),
        ("Free delivery", 0.0, None),
        ("Shipping not specified", None, None),
        ("Does not ship to United States", None, None),
        (None, None, None),
    ],
)
def test_parse_shipping(text, cost, currency):
    assert parse_shipping(text) == (cost, currency)


# --- URLs ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, item_id",
    [
        ("https://www.ebay.com/itm/123456789012", "123456789012"),
        ("https://www.ebay.com/itm/123456789012?hash=item1&var=2", "123456789012"),
        ("https://www.ebay.com/itm/Some-Title-Here/123456789012", "123456789012"),
        ("https://www.ebay.com/sch/i.html?_nkw=x", None),
    ],
)
def test_item_id_from_url(url, item_id):
    assert item_id_from_url(url) == item_id


def test_item_url_cleans_urls_and_takes_bare_numbers():
    assert item_url("123456789012") == ITEM
    assert item_url("https://www.ebay.com/itm/123456789012?hash=x&_trksid=y") == ITEM
    assert item_url("https://www.ebay.co.uk/itm/Camera/987654321098") == "https://www.ebay.co.uk/itm/987654321098"
    assert item_url("123456789012", site="www.ebay.de") == "https://www.ebay.de/itm/123456789012"
    with pytest.raises(ValueError):
        item_url("https://www.ebay.com/sch/i.html?_nkw=x")


def test_search_url():
    assert search_url("mechanical keyboard") == "https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard"
    assert search_url("https://www.ebay.com/sch/i.html?_nkw=x&_sop=15") == "https://www.ebay.com/sch/i.html?_nkw=x&_sop=15"
    with pytest.raises(ValueError):
        search_url("  ")


# --- Block pages -------------------------------------------------------------------


def test_captured_403_page_is_a_block_page():
    assert block_reason(fixture_text("block_page_403.html")) == "eBay error page"


def test_challenge_page_is_a_block_page():
    assert block_reason(fixture_text("challenge_page.html")).startswith("challenge page")
    assert block_reason("<html></html>", "https://www.ebay.com/splashui/challenge?ap=1").startswith("challenge page")


@pytest.mark.parametrize("name", ["item_page.html", "item_page_ended.html", "search_s_item.html", "search_s_card.html"])
def test_content_pages_are_not_block_pages(name):
    assert block_reason(fixture_text(name)) is None
