# eBay Price Tracker in Python With Datacenter Proxies

<a href="https://iproyal.com/datacenter-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-product"><img width="2180" height="550" alt="IPRoyal datacenter proxies" src="https://github.com/user-attachments/assets/c857fdbc-882d-4089-af87-cfa93408311d"></a>

[![tests](https://github.com/IPRoyal/ebay-price-tracker-python/actions/workflows/test.yml/badge.svg)](https://github.com/IPRoyal/ebay-price-tracker-python/actions/workflows/test.yml)

Track eBay prices with Python. Add item pages and search results, then run the tracker on a schedule. Every time it runs, you get a report of all changes that have occurred since the last run.

All the data (price, currency, title, condition, shipping, availability) is stored in a SQLite database after each run. You can export all the historical data to a CSV file.

The requests are rotated within the code through a list of IPRoyal datacenter proxies. If eBay returns a 403, 429, or a block page, the tracker backs off and tries again with the next IP. IPs that keep failing are set aside for a while.

If you want to use any other proxy instead, set its URL in `PROXY_URL`.

This repo goes with the guide [How to Scrape eBay using Python](https://iproyal.com/blog/web-scraping-ebay-python/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-blog).

## eBay's user agreement

eBay's [User Agreement](https://www.ebay.com/help/policies/member-behaviour-policies/user-agreement?id=4259) has provisions regarding automated access to its website (including web scraping). The company also provides a [robots.txt](https://www.ebay.com/robots.txt) file that lists allowed and disallowed paths for crawlers. Search result pages (`/sch/`) are included in the latter list.

So, before using our code to query eBay, make sure to read both its User Agreement and robots.txt and check that your use case is allowed.

eBay also has an official [Browse API](https://developer.ebay.com/develop/api/buy/browse_api) that allows users to search for listings and get item details. To use it, you need an application access token from eBay's OAuth client credentials flow.

## Quick start

Python 3.10 or newer.

```bash
git clone https://github.com/IPRoyal/ebay-price-tracker-python.git
cd ebay-price-tracker-python
pip install -r requirements.txt
cp proxies.example.txt proxies.txt   # then paste your proxy list into proxies.txt
python track.py add-item https://www.ebay.com/itm/123456789012 --label keyboard && python track.py run --report
```

Replace the sample item URL with the eBay listing you are interested in tracking. Any other settings go in the `.env` file (copy [`.env.example`](.env.example)).

Each later `run` compares the latest prices with those from the previous run, as in this example output:

```
Run 2 (2026-12-18T12:17:02Z) compared with each watch's previous run
- keyboard | 123456789012 Example Mechanical Keyboard, 87 Keys, Brown Switches: price USD 49.99 -> USD 44.99 (-5.00, -10.0%)
- keyboards | 111111111111 Example 75% Keyboard, Hot-Swap, RGB: price USD 34.99 -> USD 32.99 (-2.00, -5.7%)
Unchanged: 2. Watches fetched for the first time: 0.
```

The above output is from running the demo on the hand-built test pages through the local mock proxies. All listings are fictional, and prices were edited between the first and second runs.

| Command | What it does |
|---|---|
| `add-item URL [URL ...]` | Track item pages. Takes item URLs or bare item numbers (`--site www.ebay.co.uk` for other eBay sites) |
| `add-search "keywords"` | Track the first results of a search. Takes keywords or a search URL copied from your browser |
| `list` | What's tracked, with the last price seen |
| `remove ID` | Stop tracking a watch. Its history stays |
| `run` | Fetch every watch once and store the results. `--report` prints the changes after |
| `run --watchlist watchlist.txt` | Add the lines of a watchlist file first (see [`watchlist.example.txt`](watchlist.example.txt)) |
| `report [--run 3] [--csv changes.csv]` | Changes in the last run (or run 3) since each watch's previous run |
| `export output/prices.csv [--watch 2]` | Every stored row as CSV |

The `run` command also accepts `--limit 20` (maximum number of results stored per search), `--retries 3`, `--min-delay 3 --max-delay 8` (random pause between requests in seconds) and `--strategy random`.

By default, the program uses `data/prices.db` as the SQLite database file location. You can change it with the `--db` flag or by setting the `PRICE_DB` environment variable.

## Which proxy this uses and why

By default, the tracker uses [IPRoyal datacenter proxies](https://iproyal.com/datacenter-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-product), which are bought as individual IPs. In the IPRoyal dashboard you can get a Formatted Proxy List that gives each IP its own hostname and port number. HTTP and SOCKS5 have their own dedicated ports, as outlined in the [IPRoyal docs](https://docs.iproyal.com/proxies/datacenter/using-proxy-strings).

Since price tracking involves fetching the same pages over and over again at scheduled times, a fixed pool of IPs reserved for your order suits it. You'll know which IPs were used for which jobs, as the database records which proxy was used for every row. Finally, the proxies are priced per IP.

IPRoyal has a dedicated page for [price monitoring](https://iproyal.com/use-cases/price-monitoring-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-product), which is exactly this use case. You can find the latest prices on the [datacenter pricing page](https://iproyal.com/pricing/datacenter-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-product).

As there's no gateway that picks an IP address for you, we implement our own rotation in [`proxy_pool.py`](proxy_pool.py). Every request gets the next IP from the list (the default strategy is round robin) or, if `--strategy random` is passed, a random one.

How you set up the list:

- **The list:** copy [`proxies.example.txt`](proxies.example.txt) to `proxies.txt` and paste the Formatted Proxy List (Datacenter → your order → Details). Or set `IPROYAL_DATACENTER_PROXIES` to the list, comma-separated, or to another file.
- **Formats:** `host:port:user:pass`, `user:pass:host:port`, `user:pass@host:port`, a full `http://` or `socks5://` URL, or plain `host:port`.
- **Credentials:** the dashboard can change the username and password for a whole order at once. Put them in `IPROYAL_USERNAME` and `IPROYAL_PASSWORD`, and `host:port` entries use them.
- **Whitelisted IPs:** if you added your own IP in the order's Whitelisted IPs panel, list plain `host:port` entries and leave the credentials empty ([IPRoyal docs](https://docs.iproyal.com/proxies/datacenter/dashboard/order-configuration)).
- **SOCKS5:** copy the SOCKS5 list, set `IPROYAL_DATACENTER_SCHEME=socks5`, and `pip install "requests[socks]"`.

Whether eBay will serve you pages from datacenter IPs is worth measuring with your own watches. The tracker prints out all failed requests and saves them with the reason, so you can see it yourself by checking the history.

If you want to run the same scrape through both datacenter and residential IPs to compare the results, check out the `compare_proxy_types.py` script in the [python-web-scraping-libraries](https://github.com/IPRoyal/python-web-scraping-libraries) repository.

[`examples/check_proxy_list.py`](examples/check_proxy_list.py) sends a single request through every proxy in the list to ipv4.icanhazip.com and prints out the exit IP. That way you can test out a fresh list without hitting eBay.

## How it works

### Item pages

[`ebay_parser.py`](ebay_parser.py) reads two sources on an item page and lets each fill the other's gaps:

| Field | First choice | Fallback |
|---|---|---|
| Price, currency, availability, shipping cost | The page's JSON-LD (`Product` → `offers`) | `div.x-price-primary`, `.x-quantity__availability`, the shipping block |
| Title, condition, seller | `h1.x-item-title__mainTitle`, `.x-item-condition-text`, `x-sellercard-atf__info__about-seller` | JSON-LD `name` and `itemCondition` |
| Ended listing | The status message at the top of the page ("This listing was ended…") | |

Prices are returned as a numeric value with a currency code: `US $49.99` becomes 49.99 USD, `EUR 12,50` becomes 12.50 EUR, etc. If the price is a range, such as `$10.00 to $20.00`, both `price` and `price_max` are filled in. Free shipping is represented as 0.

Availability is one of `in_stock`, `out_of_stock`, `pre_order`, or `ended`, and it's stored next to the human-readable version from the page ("7 available").

Item URLs are cleaned to `https://www.ebay.com/itm/<item number>`, so tracking parameters don't create a second watch for the same listing.

### Search pages

For search watches, each result is stored as a separate row. By default, we store the first 20 results. Our parser supports both the guide's `s-item` classes (`s-item__title`, `s-item__price`, `s-item__shipping`) and the `s-card` classes (`s-card__title`, `s-card__price`, `s-card__attribute-row`), so it handles both layouts.

Cards that do not have an item number are skipped.

All test pages are hand-built (except for the block page), as a plain request for a search results page returned eBay's block page on 2026-12-18 (see [`tests/fixtures/README.md`](tests/fixtures/README.md)). To test both parsers against live pages, use `scripts/live_check.py`.

As eBay may change class names at any point, if you get empty results for some field, check the selectors against a page saved from your browser.

### Fields

`item_id`, `url`, `title`, `price`, `price_max`, `currency`, `price_text`, `condition`, `shipping_cost`, `shipping_currency`, `shipping_text`, `availability`, `availability_text`, `seller`, `source`

The database adds `run_id`, `observed_at`, `status` (`ok`, `failed`, or `not_found`), `error`, and `proxy` (host and port, no credentials).

### Pauses, retries, and the failure bench

[`ebay_client.py`](ebay_client.py) handles the requests:

- **A pause before every request** after the first, 3 to 8 seconds at random.
- **A retry on a block:** HTTP 403 or 429, eBay's error page or a challenge page (whatever the status code), a 5xx, a timeout, or a connection error. The tracker never tries to solve a challenge: it counts it as a failure and moves on.
- **Backoff, then the next IP:** 10, 20, 40 seconds, and so on, plus up to 3 seconds at random, capped at 120. A longer `Retry-After` wins. Three retries by default, then the watch is stored as failed and the run goes on.
- **The bench:** an IP that fails three times in a row sits out for 10 minutes. If every IP is benched, the run stops instead of sending more requests.
- **No retry** on 404 or 410 (the listing is gone, and the report says so), or on 407 (the proxy rejected the credentials, which a new IP won't fix).

If you start getting lots of failures, slow down: increase the pause between requests, track fewer items, or run fewer times a day. Also, remember to check eBay's terms again.

### The change report

The `report` command compares each watch in the current run with the previous successful run for that specific watch. It lists any changes in price, the high end of a price range, currency, shipping, and availability.

Additionally, it lists any new or removed search results, any listings that return a 404, and any failed fetches.

A failed run is skipped in the comparison, so the next good run compares with the last good one.

`report --csv changes.csv` writes the same changes with `old`, `new`, `delta`, and `percent` columns.

[`examples/price_drop_alert.py`](examples/price_drop_alert.py) demonstrates how to read the report programmatically and pick out all price drops above a certain threshold.

### Running on a schedule

The price tracker is designed to run once and then exit, meaning that it can be scheduled with any tool.

The commands below assume that you have created a virtual environment at `.venv`. Credentials should remain in `.env` and `proxies.txt`, both of which are included in `.gitignore`.

**cron** (Linux, macOS), every six hours:

```bash
0 */6 * * * cd /path/to/ebay-price-tracker-python && .venv/bin/python track.py run >> data/track.log 2>&1
```

**Task Scheduler** (Windows), every day at 07:00:

```bat
schtasks /Create /SC DAILY /ST 07:00 /TN "eBay price tracker" /TR "cmd /c cd /d C:\path\to\ebay-price-tracker-python && .venv\Scripts\python.exe track.py run >> data\track.log 2>&1"
```

**GitHub Actions:** copy [`examples/schedule/track-prices.yml`](examples/schedule/track-prices.yml) to the `.github/workflows/` directory in your forked or copied repository and commit a `watchlist.txt`.

You will also have to add your proxy list (comma-separated, with credentials) as a repository secret named `IPROYAL_DATACENTER_PROXIES`.

The provided workflow keeps `data/prices.db` in the Actions cache between runs and uploads the CSV and report as an artifact.

Since GitHub Actions runs happen on different machines with different IPs, IP whitelisting won't work there. You should use the username and password instead.

## Examples

| Script | What it does |
|---|---|
| [`track_one_item.py`](examples/track_one_item.py) | Fetches one item page through the proxy list and prints the parsed fields, without storing anything |
| [`check_proxy_list.py`](examples/check_proxy_list.py) | Prints the exit IP of each proxy in your list, using ipv4.icanhazip.com. It doesn't touch eBay |
| [`price_drop_alert.py`](examples/price_drop_alert.py) | Lists the items whose price fell by 5% or more (`--percent`) in the last run, from the database only |
| [`schedule/track-prices.yml`](examples/schedule/track-prices.yml) | A daily GitHub Actions run that keeps the price history between runs |

```python
from ebay_client import EbayClient
from ebay_parser import item_url, parse_item_page
from proxy_config import proxies_from_env
from proxy_pool import ProxyPool

client = EbayClient(ProxyPool(proxies_from_env(), strategy="random"))
url = item_url("123456789012")
row = parse_item_page(client.fetch(url).html, url)
print(row["price"], row["currency"], row["availability"])
```

## Changes from the guide's code

- **History instead of printouts:** the guide prints each field. The tracker stores every run in SQLite, reports changes between runs, and exports CSV with the standard library, so pandas isn't needed.
- **Numbers, not text:** prices and shipping are parsed into a number and a currency code, and price ranges into a low and a high end.
- **Requests:** the guide's requests have no proxy, timeout, or status check. Here each one goes through the proxy list, with a timeout, a check for block pages, backoff, and a retry on the next IP. The guide's 2-second pause between item pages became a 3 to 8 second pause before every request.
- **Item pages:** the price is read from the page's JSON-LD first, with the guide's `x-price-primary` selector as the fallback. The guide's comments label the primary price EUR and the approximate price USD; the parser reads the currency from the page instead.
- **Shipping:** the guide reads the first `ux-labels-values__values-content` block on the page, whatever its label. The parser reads the block inside `ux-labels-values--shipping`. The guide's location line, `find_all(...)[-1]`, raises an `IndexError` when that block has no secondary text; here a missing field is `None`.
- **Search pages:** the guide's `li.s-item` selectors are kept, and the `s-card` class names are read too. Result URLs are cleaned to `/itm/<item number>`.

## Using another proxy

Set `PROXY_URL` in `.env` and every request goes through it instead of the datacenter list:

```bash
PROXY_URL=http://user:pass@proxy.example.com:8080
```

As you're specifying only a single URL, there's nothing to rotate in the code, so any retries will go through the same URL. If your rotating proxy gateway provides a new IP for each connection, then each retry will still get a new IP. IPRoyal [residential proxies](https://iproyal.com/residential-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-product), for example, do exactly that if no session is specified.

Every request also creates a new session without carrying over any cookies, so nothing is passed on from one request to the next.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The offline tests run without requiring any proxy provider account or internet connection. Three mock proxies run locally and stand in for three datacenter IP addresses.

Each of these asks for credentials, records what the price tracker sends, and replays saved pages. The tests check that:

- consecutive requests rotate across the three proxies, with a pause between them
- 403, 429 (with `Retry-After`), eBay's error page, a challenge page, and a redirect to one lead to a backoff and a retry on the next IP; 404 and 407 don't retry
- an IP that keeps failing is benched, and a run stops when all of them are
- both parsers read the item, ended-listing, and search pages in both class sets, and prices in several formats
- two runs produce the right change report, CSV export, watchlist import, and exit codes

[`tests/fixtures/README.md`](tests/fixtures/README.md) says where each saved page comes from and which ones are hand-built. The tests run on every push ([`test.yml`](.github/workflows/test.yml)).

The live check runs through your IPRoyal datacenter proxies. It asserts that the first three IPs in the list respond from different addresses.

It also checks that both parsers can read a live eBay search results page and item page (from `LIVE_ITEM_URL` or the first search result):

```bash
python scripts/live_check.py
```

On GitHub, the live check runs manually from the Actions tab ([`live-check.yml`](.github/workflows/live-check.yml)). It requires the `IPROYAL_DATACENTER_PROXIES` secret to be set up. `IPROYAL_USERNAME` and `IPROYAL_PASSWORD` are also required if you have only `host:port` values in the list.

## Project layout

```
track.py                 command line: add, list, remove, run, report, export
tracker.py               one run: fetch each watch, parse it, store the rows
ebay_client.py           requests through the pool: pauses, backoff, next IP on a block
ebay_parser.py           item pages (JSON-LD and HTML), search pages (s-item and s-card), prices
store.py                 SQLite history, the change report, CSV export
proxy_pool.py            round robin or random rotation with a failure bench
proxy_config.py          reads the datacenter list from .env or proxies.txt (or PROXY_URL)
proxies.example.txt      proxy list format
watchlist.example.txt    watchlist format for run --watchlist
examples/                one item, proxy list check, price drop alert, GitHub Actions schedule
scripts/live_check.py    live run through IPRoyal
tests/                   offline tests with local mock proxies and saved pages
```

## Read the full guide

The guide goes over why anyone would want to collect data from eBay and what data points are available for a single listing.

It also walks you through the process of scraping a search results page and all the listings linked from it: [How to Scrape eBay using Python](https://iproyal.com/blog/web-scraping-ebay-python/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=ebay-price-tracker-python&utm_term=readme-blog).

## License

[MIT](LICENSE)
