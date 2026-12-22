"""Parse eBay item pages and search result pages.

Item pages: the parser reads the page's JSON-LD (a schema.org ``Product``
with an ``Offer``) for the price, currency, availability and shipping cost,
and the HTML for the title, condition, shipping text, quantity line and
seller, using the class names from the guide (``x-price-primary``,
``x-sellercard-atf__info__about-seller``) and eBay's ``x-item-title`` and
``x-item-condition-text`` blocks. Either source can fill in for the other.

Search pages: the parser reads result cards in two sets of class names, the
guide's ``s-item`` set and the ``s-card`` set, so it keeps working on either
layout.

Every fixture except the block page is hand-built (see
tests/fixtures/README.md), so ``scripts/live_check.py`` is the check against
eBay's live pages. Class names change; when a field comes back empty, compare
the selectors below with a page saved from your browser.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterator, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

ITEM_FIELDS = [
    "item_id",
    "url",
    "title",
    "price",
    "price_max",
    "currency",
    "price_text",
    "condition",
    "shipping_cost",
    "shipping_currency",
    "shipping_text",
    "availability",
    "availability_text",
    "seller",
    "source",
]

_ITEM_ID_RE = re.compile(r"/itm/(?:[^/?#]+/)?(\d{9,15})(?:[/?#]|$)")

# Longest first, so "US $" wins over "$".
_CURRENCY_MARKERS = (
    ("US $", "USD"),
    ("AU $", "AUD"),
    ("C $", "CAD"),
    ("CA $", "CAD"),
    ("NZ $", "NZD"),
    ("HK $", "HKD"),
    ("S$", "SGD"),
    ("£", "GBP"),
    ("€", "EUR"),
    ("$", "USD"),
)
_CURRENCY_CODES = ("USD", "EUR", "GBP", "CAD", "AUD", "CHF", "PLN", "NZD", "HKD", "SGD", "SEK", "DKK")
_CODE_RE = re.compile(r"\b(" + "|".join(_CURRENCY_CODES) + r")\b")
_NUMBER_RE = re.compile(r"\d[\d.,]*")

_AVAILABILITY = {
    "instock": "in_stock",
    "limitedavailability": "in_stock",
    "instoreonly": "in_stock",
    "onlineonly": "in_stock",
    "preorder": "pre_order",
    "presale": "pre_order",
    "backorder": "out_of_stock",
    "outofstock": "out_of_stock",
    "soldout": "out_of_stock",
    "discontinued": "out_of_stock",
}

_CONDITION = {
    "newcondition": "New",
    "usedcondition": "Used",
    "refurbishedcondition": "Refurbished",
    "damagedcondition": "Damaged",
}

# Status messages eBay shows on a listing that has ended.
_ENDED_MARKERS = (
    "this listing was ended",
    "this listing sold on",
    "the seller has ended this listing",
    "bidding has ended",
    "this listing has ended",
)

# Search titles can carry these around the real title.
_TITLE_NOISE = ("New Listing", "Opens in a new window or tab")


class ParseError(ValueError):
    """The page has no eBay item data where the parser expects it."""


@dataclass
class Price:
    value: Optional[float] = None
    currency: Optional[str] = None
    max_value: Optional[float] = None


# --- Page checks -------------------------------------------------------------


def block_reason(html: str, url: Optional[str] = None) -> Optional[str]:
    """Say why a response is a block or challenge page instead of content, or None.

    - eBay's error page (``Error Page | eBay``, "Something went wrong on our
      end"): what a plain request got for a search page on 2026-12-18, with
      HTTP 403 (tests/fixtures/block_page_403.html).
    - A redirect to ``/splashui/`` or a page titled "Pardon Our Interruption":
      eBay's bot check, as eBay users describe it on the eBay Community forum.
      Not captured; the tests use a hand-built page.

    The tracker never tries to solve a challenge. It backs off and moves on.
    """
    if url and "/splashui/" in url:
        return "challenge page (/splashui/)"
    head = html[:20000]
    if "Pardon Our Interruption" in head:
        return "challenge page (Pardon Our Interruption)"
    if "Error Page | eBay" in head and "Something went wrong on our end" in html:
        return "eBay error page"
    return None


def is_block_page(html: str, url: Optional[str] = None) -> bool:
    return block_reason(html, url) is not None


# --- URLs ----------------------------------------------------------------------


def item_id_from_url(url: str) -> Optional[str]:
    """The numeric item ID in an eBay item URL, e.g. /itm/123456789012 or /itm/slug/123456789012."""
    match = _ITEM_ID_RE.search(urlsplit(url).path + "/")
    return match.group(1) if match else None


def item_url(url_or_id: str, site: str = "www.ebay.com") -> str:
    """A clean item URL, ``https://www.ebay.com/itm/<id>``, from a URL or a bare item ID.

    Query strings (tracking and hash parameters) are dropped, so the same
    listing always gets the same URL. The URL's own host and scheme are kept,
    so ebay.co.uk or ebay.de items stay on their site.
    """
    url_or_id = url_or_id.strip()
    if url_or_id.isdigit():
        return f"https://{site}/itm/{url_or_id}"
    item_id = item_id_from_url(url_or_id)
    if not item_id:
        raise ValueError(f"no eBay item ID in {url_or_id!r}: use an /itm/ URL or the item number")
    parts = urlsplit(url_or_id)
    return f"{parts.scheme or 'https'}://{parts.netloc or site}/itm/{item_id}"


def search_url(query_or_url: str, site: str = "www.ebay.com") -> str:
    """A search URL from keywords, or the URL itself if one is given."""
    query_or_url = query_or_url.strip()
    if "://" in query_or_url:
        return query_or_url
    if not query_or_url:
        raise ValueError("the search query is empty")
    return f"https://{site}/sch/i.html?_nkw={quote_plus(query_or_url)}"


# --- Prices and shipping ---------------------------------------------------------


def _to_number(token: str) -> Optional[float]:
    token = token.strip(".,")
    if not token:
        return None
    if "," in token and "." in token:
        # The last separator is the decimal one: 1,299.00 or 1.299,00
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "," in token:
        whole, _, decimals = token.rpartition(",")
        token = f"{whole.replace(',', '')}.{decimals}" if len(decimals) == 2 else token.replace(",", "")
    elif token.count(".") > 1:
        whole, _, decimals = token.rpartition(".")
        token = f"{whole.replace('.', '')}.{decimals}" if len(decimals) == 2 else token.replace(".", "")
    try:
        return round(float(token), 2)
    except ValueError:
        return None


def _currency(text: str) -> Optional[str]:
    code = _CODE_RE.search(text)
    if code:
        return code.group(1)
    for marker, currency in _CURRENCY_MARKERS:
        if marker in text:
            return currency
    return None


def parse_price(text: Optional[str]) -> Price:
    """Read a price such as ``US $49.99``, ``EUR 12,50``, ``£8.00`` or ``$10.00 to $20.00``.

    A range gives the low end as ``value`` and the high end as ``max_value``.
    """
    if not text:
        return Price()
    text = " ".join(text.split())
    numbers = [n for n in (_to_number(t) for t in _NUMBER_RE.findall(text)) if n is not None]
    if not numbers:
        return Price(currency=_currency(text))
    max_value = numbers[1] if " to " in text and len(numbers) > 1 else None
    return Price(numbers[0], _currency(text), max_value)


def parse_shipping(text: Optional[str]) -> Tuple[Optional[float], Optional[str]]:
    """Shipping cost and currency from a line such as ``+$5.99 shipping`` or ``Free delivery``.

    Free shipping is 0.0. A line with no amount ("Shipping not specified",
    "Does not ship to ...") gives (None, None).
    """
    if not text:
        return None, None
    if re.search(r"\bfree\b", text, re.IGNORECASE):
        return 0.0, None
    price = parse_price(text)
    return price.value, price.currency if price.value is not None else None


def _availability_from_text(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    low = text.lower()
    if "out of stock" in low or "sold out" in low:
        return "out_of_stock"
    if "available" in low or "last one" in low or re.search(r"\d+\s+left", low):
        return "in_stock"
    return None


def _schema_value(value: Any, table: dict) -> Optional[str]:
    if not isinstance(value, str) or not value:
        return None
    key = value.rstrip("/").rsplit("/", 1)[-1].lower()
    return table.get(key)


# --- Helpers -------------------------------------------------------------------


def _text(node: Optional[Tag]) -> Optional[str]:
    if node is None:
        return None
    text = " ".join(node.get_text(" ", strip=True).split())
    return text or None


def _clean_title(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    for noise in _TITLE_NOISE:
        text = text.replace(noise, " ")
    text = " ".join(text.split())
    return text or None


def _json_ld_objects(soup: BeautifulSoup) -> Iterator[dict]:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if "@graph" in node:
                    stack.append(node["@graph"])
                yield node


def _is_product(node: dict) -> bool:
    kind = node.get("@type")
    return kind == "Product" or (isinstance(kind, list) and "Product" in kind)


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _from_json_ld(soup: BeautifulSoup) -> dict:
    product = next((node for node in _json_ld_objects(soup) if _is_product(node)), None)
    if product is None:
        return {}
    offer = _first(product.get("offers")) or {}
    if not isinstance(offer, dict):
        offer = {}
    price = offer.get("price", offer.get("lowPrice"))
    out = {
        "title": product.get("name"),
        "price": _to_number(str(price)) if price not in (None, "") else None,
        "price_max": _to_number(str(offer["highPrice"])) if offer.get("highPrice") not in (None, "") else None,
        "currency": offer.get("priceCurrency"),
        "availability": _schema_value(offer.get("availability"), _AVAILABILITY),
        "condition": _schema_value(offer.get("itemCondition"), _CONDITION),
    }
    rate = _first(offer.get("shippingDetails"))
    rate = rate.get("shippingRate") if isinstance(rate, dict) else None
    if isinstance(rate, dict) and rate.get("value") not in (None, ""):
        out["shipping_cost"] = _to_number(str(rate["value"]))
        out["shipping_currency"] = rate.get("currency")
    return {key: value for key, value in out.items() if value is not None}


def _from_html(soup: BeautifulSoup) -> dict:
    out: dict = {}
    title = soup.select_one("h1.x-item-title__mainTitle") or soup.select_one("[data-testid='x-item-title'] h1")
    out["title"] = _text(title)

    price_block = soup.select_one("div.x-price-primary")
    price_text = _text(price_block.select_one("span.ux-textspans") if price_block else None) or _text(price_block)
    if price_text:
        price = parse_price(price_text)
        out.update(price_text=price_text, price=price.value, price_max=price.max_value, currency=price.currency)

    out["condition"] = _text(soup.select_one(".x-item-condition-text .ux-textspans")) or _text(
        soup.select_one(".x-item-condition-value .ux-textspans")
    )

    shipping = soup.select_one("div.ux-labels-values--shipping .ux-labels-values__values-content")
    shipping_text = _text(shipping)
    if shipping_text:
        cost, currency = parse_shipping(shipping_text)
        out.update(shipping_text=shipping_text, shipping_cost=cost, shipping_currency=currency)

    quantity = _text(soup.select_one(".x-quantity__availability")) or _text(soup.select_one("#qtyAvailability"))
    out["availability_text"] = quantity
    out["availability"] = _availability_from_text(quantity)

    status = _text(soup.select_one(".d-statusmessage")) or ""
    if any(marker in status.lower() for marker in _ENDED_MARKERS):
        out["availability"] = "ended"
        out["availability_text"] = status

    seller = soup.select_one("div.x-sellercard-atf__info__about-seller")
    out["seller"] = _text(seller.select_one("span.ux-textspans--BOLD") if seller else None)
    return {key: value for key, value in out.items() if value is not None}


# --- Item pages ------------------------------------------------------------------


def parse_item_page(html: str, url: str) -> dict:
    """Return one row of ITEM_FIELDS for an item page.

    JSON-LD wins for the price, currency, availability and shipping cost; the
    HTML wins for the title, condition and the text fields. An ended listing
    (the status message at the top) is ``availability = "ended"`` whatever the
    JSON-LD says. Missing values are None.
    """
    soup = BeautifulSoup(html, "html.parser")
    ld = _from_json_ld(soup)
    page = _from_html(soup)
    if not ld and not page.get("title") and page.get("price") is None:
        raise ParseError("no JSON-LD product and no item title or price on the page")

    row = {field: None for field in ITEM_FIELDS}
    row["item_id"] = item_id_from_url(url)
    row["url"] = url
    for key in ("price", "price_max", "currency", "availability", "shipping_cost", "shipping_currency"):
        row[key] = ld.get(key, page.get(key))
    for key in ("title", "condition", "price_text", "shipping_text", "availability_text", "seller"):
        row[key] = page.get(key, ld.get(key))
    if page.get("availability") == "ended":
        row["availability"] = "ended"
    if row["shipping_cost"] == 0.0 and row["shipping_currency"] is None:
        row["shipping_currency"] = row["currency"]
    sources = [name for name, data in (("json-ld", ld), ("html", page)) if data]
    row["source"] = "+".join(sources)
    return row


# --- Search pages ----------------------------------------------------------------


def _cards(soup: BeautifulSoup) -> List[Tag]:
    cards = soup.select("li.s-item, li.s-card")
    if not cards:
        cards = soup.select("div.su-card-container")
    return cards


def _card_link(card: Tag, base_url: str) -> Optional[str]:
    for link in card.select("a.s-item__link[href], a.su-link[href], a[href*='/itm/']"):
        href = urljoin(base_url, link["href"])
        if item_id_from_url(href):
            return href
    return None


def _card_shipping(card: Tag) -> Optional[str]:
    text = _text(card.select_one("span.s-item__shipping, span.s-item__logisticsCost"))
    if text:
        return text
    for row in card.select(".s-card__attribute-row"):
        row_text = _text(row) or ""
        if re.search(r"shipping|delivery|postage", row_text, re.IGNORECASE):
            return row_text
    return None


def parse_search_page(html: str, base_url: str, limit: Optional[int] = None) -> List[dict]:
    """Return one row of ITEM_FIELDS per result card, in page order.

    Cards without an item link (such as the "Shop on eBay" placeholder) are
    skipped. Search cards carry no availability or seller, so those stay None.
    """
    soup = BeautifulSoup(html, "html.parser")
    rows: List[dict] = []
    seen = set()
    for card in _cards(soup):
        title = _clean_title(_text(card.select_one(".s-item__title, .s-card__title")))
        if not title or title.lower().startswith("shop on ebay"):
            continue
        link = _card_link(card, base_url)
        item_id = card.get("data-listingid") or (item_id_from_url(link) if link else None)
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        price_text = _text(card.select_one(".s-item__price, .s-card__price"))
        price = parse_price(price_text)
        shipping_text = _card_shipping(card)
        cost, shipping_currency = parse_shipping(shipping_text)
        parts = urlsplit(link or base_url)
        row = {field: None for field in ITEM_FIELDS}
        row.update(
            item_id=item_id,
            url=f"{parts.scheme}://{parts.netloc}/itm/{item_id}",
            title=title,
            price=price.value,
            price_max=price.max_value,
            currency=price.currency,
            price_text=price_text,
            condition=_text(card.select_one(".s-item__subtitle .SECONDARY_INFO, .s-card__subtitle")),
            shipping_cost=cost,
            shipping_currency=shipping_currency or (price.currency if cost is not None else None),
            shipping_text=shipping_text,
            source="search",
        )
        rows.append(row)
        if limit is not None and len(rows) >= limit:
            break
    return rows
