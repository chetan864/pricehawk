"""CSV output that spreadsheets can open safely: a cell that starts with = + - @ (or tab/CR)
is prefixed with a quote so a product title from the store can't run as a formula."""
from __future__ import annotations

import csv

_RISKY = ("=", "+", "-", "@", "\t", "\r")


def cell(v):
    if isinstance(v, str) and v.startswith(_RISKY):
        try:
            float(v)  # plain negative numbers stay numbers
            return v
        except ValueError:
            return "'" + v
    return v


def write_rows(path, header: list[str], rows: list[list]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([cell(x) for x in r])
