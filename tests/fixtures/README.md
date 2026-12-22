# Test fixtures

Captured on 2026-12-18:

- `block_page_403.html`: `GET https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard` with a plain request (curl, no proxy, User-Agent `Mozilla/5.0 (compatible; ebay-price-tracker-python)`). eBay answered with HTTP 403 (`Server: AkamaiGHost`) and this page, unchanged: the title "Error Page | eBay", "Something went wrong on our end" and a reference number. The page holds no IP address of ours. After this answer we stopped requesting eBay pages, so there's no live search or item page to test against. The block and retry tests use this page.

Hand-built (not captures; made-up listings, item numbers and prices):

- `item_page.html`: an item page with a JSON-LD `Product` and the HTML blocks the parser reads (`x-item-title__mainTitle`, `x-item-condition-text`, `x-price-primary`, `x-quantity__availability`, `x-sellercard-atf__info__about-seller`, `ux-labels-values--shipping`). The class names follow the guide's code and the names other published eBay scrapers use.
- `item_page_ended.html`: an ended listing on an ebay.co.uk-style page with no JSON-LD: the status message, a GBP price and free postage.
- `search_s_item.html`: a search page in the guide's `s-item` class names, with a "Shop on eBay" card that has no item number, a "New Listing" title prefix, a price range, free shipping and "Shipping not specified".
- `search_s_card.html`: a search page in the `s-card` class names (`data-listingid`, `s-card__title`, `s-card__price`, `s-card__attribute-row`).
- `challenge_page.html`: a page titled "Pardon Our Interruption", the title eBay users quote on the eBay Community forum for eBay's bot check. Only the title matters to the tests.

Run `python scripts/live_check.py` to check both parsers against live eBay pages through your proxies.
