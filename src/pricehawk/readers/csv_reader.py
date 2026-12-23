from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

from ..ledger import IST, Observation
from ..money import to_paise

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


def read_price_csv(path: str | Path, channel: str | None = None, backfill: bool = False) -> list[Observation]:
    """A plain price list: one row per SKU with price and, if a discount is shown, the struck-through price.
    With backfill=True the file holds past prices (needs a date column) and is labelled as declared by the seller."""
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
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
            try:
                price = to_paise(row.get(cols["price"]))
            except ValueError as exc:
                raise ValueError(f"{path} row {i}: {exc}") from exc
            if price is None:
                continue
            ob = Observation(
                sku=sku,
                price=price,
                compare_at=to_paise(row.get(cols["compare_at"])) if "compare_at" in cols else None,
                mrp=to_paise(row.get(cols["mrp"])) if "mrp" in cols else None,
                title=(row.get(cols["title"]) or "").strip() if "title" in cols else "",
                channel=channel or ((row.get(cols["channel"]) or "").strip() if "channel" in cols else "") or "store",
                effective_at=parse_date(row[cols["date"]]) if "date" in cols and row.get(cols["date"]) else None,
                source="declared-backfill" if backfill else "csv",
            )
            if not backfill and ob.effective_at:
                # a live capture is stamped now; the file's date is only kept if it's today
                ob.effective_at = None
            out.append(ob)
    return out


def read_orders_csv(path: str | Path, channel: str = "store") -> list[Observation]:
    """Rebuild past prices from an order export (Shopify 'Export orders' CSV or any file with
    date, SKU and unit price). Each sold line is proof of the price charged that day."""
    alias = {
        "date": ["created at", "order date", "date", "paid at"],
        "sku": ["lineitem sku", "sku", "seller sku"],
        "price": ["lineitem price", "unit price", "item price", "price"],
        "title": ["lineitem name", "product name", "item name", "title"],
        "compare_at": ["lineitem compare at price", "compare at price"],
    }
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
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
        seen = set()
        for row in reader:
            sku = (row.get(cols["sku"]) or "").strip()
            when = (row.get(cols["date"]) or "").strip()
            if not sku or not when:
                continue
            price = to_paise(row.get(cols["price"]))
            if price is None:
                continue
            iso = parse_date(when)
            dedupe = (sku, iso[:10], price)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            out.append(Observation(sku=sku, price=price,
                                   compare_at=to_paise(row.get(cols["compare_at"])) if "compare_at" in cols else None,
                                   title=(row.get(cols["title"]) or "").strip() if "title" in cols else "",
                                   channel=channel, effective_at=iso, source="orders-backfill"))
    return out
