"""One tracking run: fetch every active watch, parse it, store what was seen.

A page that can't be fetched or read is stored as a ``failed`` row with the
reason, and the run moves on to the next watch. Two things stop the run
early, because more requests wouldn't help:

- every proxy in the pool is benched (``NoProxyAvailable``)
- a proxy answered 407 (``ProxyAuthFailed``): the credentials are wrong
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from typing import List, Optional

import store
from ebay_client import Blocked, EbayClient, NotFound, ProxyAuthFailed
from ebay_parser import ParseError, item_id_from_url, parse_item_page, parse_search_page
from proxy_pool import NoProxyAvailable

logger = logging.getLogger(__name__)


@dataclass
class RunResult:
    run_id: int
    pages: int = 0
    failed: int = 0
    items: int = 0
    stopped: Optional[str] = None  # why the run stopped early, if it did
    auth_failed: bool = False
    errors: List[str] = field(default_factory=list)


def run_watches(
    conn: sqlite3.Connection,
    client: EbayClient,
    search_limit: int = 20,
    watch_ids: Optional[List[int]] = None,
) -> RunResult:
    """Fetch each active watch once and store the results as a new run."""
    todo = [w for w in store.watches(conn) if watch_ids is None or w["id"] in watch_ids]
    result = RunResult(store.start_run(conn))
    for watch in todo:
        name = store.watch_name(watch)
        try:
            page = client.fetch(watch["target"])
            if watch["kind"] == "item":
                rows = [parse_item_page(page.html, watch["target"])]
            else:
                rows = parse_search_page(page.html, page.final_url, limit=search_limit)
                if not rows:
                    raise ParseError("no result cards on the search page")
            result.items += store.add_observations(conn, result.run_id, watch["id"], rows, proxy=page.proxy)
            result.pages += 1
            logger.info("%s: %d row(s) via %s", name, len(rows), page.proxy)
        except NotFound as exc:
            store.add_observations(
                conn, result.run_id, watch["id"],
                [{"item_id": item_id_from_url(watch["target"]), "url": watch["target"]}],
                status="not_found", error=str(exc),
            )
            result.pages += 1
        except (Blocked, ParseError) as exc:
            _fail(conn, result, watch, f"{type(exc).__name__}: {exc}")
        except NoProxyAvailable as exc:
            _fail(conn, result, watch, f"NoProxyAvailable: {exc}")
            result.stopped = f"Stopped early: {exc}. Slow down (longer pauses, fewer watches) before the next run."
            break
        except ProxyAuthFailed as exc:
            _fail(conn, result, watch, f"ProxyAuthFailed: {exc}")
            result.stopped = f"Stopped early: {exc}."
            result.auth_failed = True
            break
    store.finish_run(conn, result.run_id, result.pages, result.failed)
    return result


def _fail(conn, result: RunResult, watch, error: str) -> None:
    item_id = item_id_from_url(watch["target"]) if watch["kind"] == "item" else None
    store.add_observations(conn, result.run_id, watch["id"], [{"item_id": item_id, "url": watch["target"]}],
                           status="failed", error=error)
    result.failed += 1
    result.errors.append(f"{store.watch_name(watch)}: {error}")
    logger.warning("%s: %s", store.watch_name(watch), error)
