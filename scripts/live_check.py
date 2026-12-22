"""Live check through IPRoyal datacenter proxies.

Run it before publishing and after any change:

    python scripts/live_check.py

It needs IPROYAL_DATACENTER_PROXIES (or proxies.txt), plus IPROYAL_USERNAME
and IPROYAL_PASSWORD if the list entries are host:port only. Read eBay's User
Agreement first: the last two checks load one eBay search page and one item
page.

1. the first three proxies in the list answer, and exit from different IPs
   (icanhazip)
2. the search parser reads a live eBay search page
3. the item parser reads a live eBay item page: LIVE_ITEM_URL if set,
   otherwise the first search result. The item and search fixtures are
   hand-built, so these two checks are the only ones against eBay's real
   layout.

Exits with 1 if any check fails.
"""

import json
import os
import sys

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ebay_client import EbayClient  # noqa: E402
from ebay_parser import item_url, parse_item_page, parse_search_page, search_url  # noqa: E402
from proxy_config import load_dotenv_if_present, proxies_from_env, proxy_label  # noqa: E402
from proxy_pool import ProxyPool  # noqa: E402

IP_URL = "https://ipv4.icanhazip.com"
SEARCH = "mechanical keyboard"


def exit_ip(proxy: str) -> str:
    response = requests.get(IP_URL, proxies={"http": proxy, "https": proxy}, timeout=30)
    response.raise_for_status()
    return response.text.strip()


def main() -> int:
    load_dotenv_if_present()
    env = dict(os.environ)
    env.pop("PROXY_URL", None)
    failures = []

    proxies = proxies_from_env(env)
    ips = []
    for proxy in proxies[:3]:
        try:
            ip = exit_ip(proxy)
            ips.append(ip)
            print(f"{proxy_label(proxy)} exits from {ip}")
        except requests.RequestException as exc:
            failures.append(f"{proxy_label(proxy)}: {type(exc).__name__}")
    if len(proxies) > 1 and len(set(ips)) < 2:
        failures.append("the first proxies in the list don't exit from different IPs")

    client = EbayClient(ProxyPool(proxies))
    try:
        url = search_url(SEARCH)
        page = client.fetch(url)
        results = parse_search_page(page.html, page.final_url, limit=10)
        print(f"search via {page.proxy}: {len(results)} results, first: "
              f"{json.dumps({k: results[0][k] for k in ('item_id', 'title', 'price', 'currency')}) if results else None}")
        if not results or results[0]["price"] is None:
            failures.append("search page parsed with no results or no price")

        target = os.environ.get("LIVE_ITEM_URL", "").strip() or (results[0]["url"] if results else "")
        if target:
            target = item_url(target)
            page = client.fetch(target)
            item = parse_item_page(page.html, target)
            print(f"item via {page.proxy}:", json.dumps(
                {k: item[k] for k in ("item_id", "title", "price", "currency", "condition", "shipping_cost",
                                      "availability", "source")}, ensure_ascii=False))
            if not item.get("title") or item.get("price") is None:
                failures.append("item page parsed without a title or price")
        else:
            failures.append("no item URL to check (set LIVE_ITEM_URL)")
    except Exception as exc:  # report it, then fail
        failures.append(f"eBay: {type(exc).__name__}: {exc}")

    if failures:
        print("\nFAILED:\n- " + "\n- ".join(failures))
        return 1
    print("\nAll live checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
