"""Send one request through each proxy in your list and print the IP it exits from.

It asks ipv4.icanhazip.com, not eBay, so you can check a new list (or new
credentials) without sending anything to eBay.

    python examples/check_proxy_list.py
"""

import os
import sys
import time

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from proxy_config import load_dotenv_if_present, proxies_from_env, proxy_label  # noqa: E402

IP_URL = "https://ipv4.icanhazip.com"


def check(proxy: str) -> str:
    started = time.monotonic()
    try:
        response = requests.get(IP_URL, proxies={"http": proxy, "https": proxy}, timeout=20)
    except requests.RequestException as exc:
        return f"failed ({type(exc).__name__})"
    if response.status_code != 200:
        return f"HTTP {response.status_code}"
    return f"{response.text.strip()} in {time.monotonic() - started:.2f}s"


def main() -> int:
    load_dotenv_if_present()
    proxies = proxies_from_env()
    print(f"{len(proxies)} proxies")
    results = []
    for proxy in proxies:
        result = check(proxy)
        results.append(result)
        print(f"{proxy_label(proxy):<24} {result}")
    exits = {r.split()[0] for r in results if " in " in r}
    print(f"{len(exits)} different exit IPs from {len(proxies)} proxies")
    return 0 if exits else 1


if __name__ == "__main__":
    sys.exit(main())
