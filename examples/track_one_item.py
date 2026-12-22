"""Fetch one eBay item page through the proxy list and print what the parser reads.

Nothing is stored: use it to check an item before you add it to the tracker.

    python examples/track_one_item.py https://www.ebay.com/itm/123456789012
    python examples/track_one_item.py 123456789012 --site www.ebay.co.uk
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from ebay_client import EbayClient  # noqa: E402
from ebay_parser import item_url, parse_item_page  # noqa: E402
from proxy_config import load_dotenv_if_present, proxies_from_env  # noqa: E402
from proxy_pool import ProxyPool  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("item", help="An item URL or item number")
    parser.add_argument("--site", default="www.ebay.com")
    args = parser.parse_args()

    load_dotenv_if_present()
    url = item_url(args.item, args.site)
    client = EbayClient(ProxyPool(proxies_from_env()))
    page = client.fetch(url)
    row = parse_item_page(page.html, url)
    print(f"Fetched via {page.proxy} after {page.attempts} attempt(s)")
    print(json.dumps(row, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
