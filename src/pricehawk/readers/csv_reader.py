from __future__ import annotations

import csv
import datetime as dt
import io
from pathlib import Path

from ..ledger import IST, Observation, ist_date, parse_ts
from ..money import row_prices


def open_text(path):
    """The file as text. Excel saves "Unicode Text" as UTF-16, which is read too."""
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{path}: can't read this file's letters. In Excel, choose Save As and 'CSV UTF-8'") from None
    return io.StringIO(text.replace("\0", ""), newline="")


def table(f):
    head = f.readline()
    f.seek(0)
    return csv.DictReader(f, delimiter="\t" if "\t" in head and "," not in head else ",")

ALIASES = {
    "sku": ["sku", "variant sku", "seller sku", "sku id", "item sku", "product id", "asin", "fsn", "id"],
    "title": ["title", "name", "product name", "product title", "item name"],
    "price": ["price", "selling price", "sale price", "variant price", "your price", "offer price", "special price"],
    "compare_at": ["compare_at_price", "compare at price", "compare-at price", "variant compare at price",
                   "was price", "strike price", "strikethrough price", "list price", "original price", "regular price"],
    "mrp": ["mrp", "maximum retail price"],
    "date": ["date", "effective_at", "effective date", "price date", "as of"],
    "channel": ["channel", "marketplace", "store", "platform"],
}


def _norm(h: str) -> str:
    return h.strip().lower().replace("_", " ").replace("\ufeff", "")


def _map(headers: list[str]) -> dict[str, str]:
    norm = {_norm(h): h for h in headers}
    found = {}
    for field, names in ALIASES.items():
        for n in names:
            if _norm(n) in norm:
                found[field] = norm[_norm(n)]
                break
    return found


def parse_date(text: str) -> str:
    """Return ISO time. Accepts 2026-12-01, 01/12/2026 (day first, Indian style), or full ISO times."""
    text = text.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y"):
        try:
            t = dt.datetime.strptime(text, fmt)
            if t.tzinfo is None:
                t = t.replace(tzinfo=IST, hour=t.hour or 0)
            return t.isoformat()
        except ValueError:
            pass
    t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=IST)).isoformat()


def skipped(skips, price):
    if skips is not None:
        k = "blank" if price is None else "zero"
        skips[k] = skips.get(k, 0) + 1


def read_price_csv(path: str | Path, channel: str | None = None, backfill: bool = False, skips: dict | None = None) -> list[Observation]:
    """A plain price list: one row per SKU with price and, if a discount is shown, the struck-through price.
    With backfill=True the file holds past prices (needs a date column) and is labelled as declared by the seller."""
    out = []
    with open_text(path) as f:
        reader = table(f)
        cols = _map(reader.fieldnames or [])
        for need in ("sku", "price"):
            if need not in cols:
                raise ValueError(f"{path}: no {need} column (found: {', '.join(reader.fieldnames or [])})")
        if backfill and "date" not in cols:
            raise ValueError(f"{path}: past prices need a date column")
        for i, row in enumerate(reader, 2):
            sku = (row.get(cols["sku"]) or "").strip()
            if not sku:
                continue
            money = row_prices(i, path, **{k: row.get(cols[k]) if k in cols else None for k in ("price", "compare_at", "mrp")})
            if not money["price"]:                # blank, or 0 (a gift or a sample): no price anyone was charged
                skipped(skips, money["price"])
                continue
            ob = Observation(
                sku=sku,
                **money,
                title=(row.get(cols["title"]) or "").strip() if "title" in cols else "",
                channel=channel or ((row.get(cols["channel"]) or "").strip().lower() if "channel" in cols else "") or "store",
                effective_at=parse_date(row[cols["date"]]) if "date" in cols and row.get(cols["date"]) else None,
                source="declared-backfill" if backfill else "csv",
            )
            if not backfill and ob.effective_at:
                # a live capture is stamped now; the file's date is only kept if it's today
                ob.effective_at = None
            out.append(ob)
    return out


def read_orders_csv(path: str | Path, channel: str | None = None, skips: dict | None = None) -> list[Observation]:
    """Rebuild past prices from an order export (Shopify 'Export orders' CSV or any file with
    date, SKU and unit price). Each sold line is proof of the price charged that day. A Shopify export goes under the
    channel 'shopify', the same as its product export, so the two histories join up."""
    alias = {
        "date": ["created at", "order date", "date", "paid at"],
        "sku": ["lineitem sku", "sku", "seller sku"],
        "price": ["lineitem price", "unit price", "item price", "price"],
        "title": ["lineitem name", "product name", "item name", "title"],
        "compare_at": ["lineitem compare at price", "compare at price"],
    }
    out = []
    with open_text(path) as f:
        reader = table(f)
        norm = {_norm(h): h for h in reader.fieldnames or []}
        cols = {}
        for field, names in alias.items():
            for n in names:
                if n in norm:
                    cols[field] = norm[n]
                    break
        for need in ("date", "sku", "price"):
            if need not in cols:
                raise ValueError(f"{path}: order export has no {need} column")
        if channel is None:
            channel = "shopify" if "lineitem sku" in norm else "store"
        for i, row in enumerate(reader, 2):
            sku = (row.get(cols["sku"]) or "").strip()
            when = (row.get(cols["date"]) or "").strip()
            if not sku or not when:
                continue
            money = row_prices(i, path, **{k: row.get(cols[k]) if k in cols else None for k in ("price", "compare_at")})
            if not money["price"]:                # a free gift, a replacement, a 100% coupon
                skipped(skips, money["price"])
                continue
            try:
                iso = parse_date(when)
            except ValueError:
                raise ValueError(f"{path} row {i}: not a date: {when!r}") from None
            out.append(Observation(sku=sku, **money,
                                   title=(row.get(cols["title"]) or "").strip() if "title" in cols else "",
                                   channel=channel, effective_at=iso, source="orders-backfill"))
    # One line per price change is enough. The order in time matters: 500, 300, 500 in one day ended at 500.
    out.sort(key=lambda o: (o.sku, parse_ts(o.effective_at)))
    keep, last = [], None
    for o in out:
        if last is None or (last.sku, last.price, ist_date(last.effective_at)) != (o.sku, o.price, ist_date(o.effective_at)):
            keep.append(o)
        last = o
    return keep
