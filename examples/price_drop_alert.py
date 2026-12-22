"""Print the items whose price fell by at least a given share in the last run.

Reads the tracker's database only; it sends no requests. Hook the output into
email or chat from your scheduler if you want alerts.

    python examples/price_drop_alert.py              # drops of 5% or more
    python examples/price_drop_alert.py --percent 10
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import store  # noqa: E402


def drops(conn, percent: float, run_id=None):
    """Price changes in the run whose fall is at least ``percent`` percent."""
    report = store.changes(conn, run_id)
    return [c for c in report.changes if c.change == "price" and c.percent is not None and c.percent <= -percent]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--percent", type=float, default=5.0, help="Smallest drop to report, in percent")
    parser.add_argument("--db", default=os.environ.get("PRICE_DB") or os.path.join("data", "prices.db"))
    args = parser.parse_args()

    conn = store.connect(args.db)
    found = drops(conn, args.percent)
    for change in found:
        print(f"{change.title}: {change.old:,.2f} -> {change.new:,.2f} ({change.percent:+.1f}%) {change.url}")
    if not found:
        print(f"No drops of {args.percent:g}% or more in the last run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
