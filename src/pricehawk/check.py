"""Discount check: is each strike-through price the legal prior price?"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .ledger import IST, ist_date
from .money import fmt
from .prior import PriorPrice, history, prior_price, sale_start

FINE, NEEDS_FIX, INFLATED, NO_DISCOUNT = "fine", "needs fix", "inflated", "no discount shown"


@dataclass
class Finding:
    sku: str
    channel: str
    title: str
    price: int
    compare_at: int | None
    mrp: int | None
    status: str  # one of the four above
    reason: str
    suggested_compare_at: int | None
    prior: PriorPrice | None

    def as_dict(self) -> dict:
        p = self.prior
        return {
            "sku": self.sku, "channel": self.channel, "title": self.title,
            "price": self.price, "compare_at": self.compare_at, "mrp": self.mrp,
            "status": self.status, "reason": self.reason,
            "suggested_compare_at": self.suggested_compare_at,
            "prior_price": p.prior if p else None,
            "announced_on": p.announced_on.isoformat() if p else None,
            "window": [p.window_start.isoformat(), p.window_end.isoformat()] if p else None,
            "days_known": p.days_known if p else None,
            "coverage": p.coverage_note if p else None,
        }


def latest_listings(entries: list[dict]) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for key in {(e["channel"], e["sku"]) for e in entries}:
        hist = history(entries, key[1], key[0])
        if hist:
            out[key] = hist[-1]
    return out


def check_listing(entries: list[dict], sku: str, channel: str, announced_on: dt.date | None = None,
                  tolerance: int = 0) -> Finding:
    hist = history(entries, sku, channel)
    cur = hist[-1]
    price, ca, mrp = cur["price"], cur.get("compare_at"), cur.get("mrp")
    title = next((e["title"] for e in reversed(hist) if e.get("title")), "")
    if ca is None or ca <= price:
        return Finding(sku, channel, title, price, ca, mrp, NO_DISCOUNT,
                       "No struck-through price is shown, so the prior-price rule doesn't apply. "
                       "If you call it a sale anywhere else (banner, ad), check it before you do.",
                       None, None)
    start = announced_on or sale_start(hist) or ist_date(cur["effective_at"])
    pp = prior_price(entries, sku, channel, start)
    return classify(sku, channel, title, price, ca, mrp, pp, start, tolerance)


def classify(sku, channel, title, price, ca, mrp, pp: PriorPrice, start: dt.date, tolerance: int = 0) -> Finding:
    if ca is None or ca <= price:
        return Finding(sku, channel, title, price, ca, mrp, NO_DISCOUNT,
                       "No struck-through price is shown, so the prior-price rule doesn't apply.", None, pp)
    if pp.prior is None:
        return Finding(sku, channel, title, price, ca, mrp, NEEDS_FIX,
                       f"A 'was {fmt(ca)}' price is shown but there's no price record before "
                       f"{start:%d %b %Y}, so it can't be proved. Log prices for 30 days, or "
                       "backfill from your order export.", None, pp)
    prior = pp.prior
    mrp_note = ""
    if mrp is not None and ca == mrp and mrp != prior:
        mrp_note = " The struck-through price is the MRP, but the rule asks for the 30-day low."
    partial = "" if pp.complete else f" ({pp.coverage_note})"
    if price >= prior:
        return Finding(sku, channel, title, price, ca, mrp, NEEDS_FIX,
                       f"Shown as a discount, but {fmt(price)} isn't below the 30-day low of "
                       f"{fmt(prior)} (seen {pp.lowest_seen_on:%d %b}). Drop the strike-through, "
                       f"or price below {fmt(prior)}.{mrp_note}{partial}", None, pp)
    if ca - prior > tolerance:
        return Finding(sku, channel, title, price, ca, mrp, INFLATED,
                       f"Shows 'was {fmt(ca)}', but the lowest price in the 30 days before "
                       f"{start:%d %b} was {fmt(prior)} (on {pp.lowest_seen_on:%d %b}). "
                       f"Show {fmt(prior)} as the prior price.{mrp_note}{partial}", prior, pp)
    if prior - ca > tolerance:
        return Finding(sku, channel, title, price, ca, mrp, NEEDS_FIX,
                       f"Shows 'was {fmt(ca)}', lower than the 30-day low of {fmt(prior)}. The rule "
                       f"asks for the prior price itself, so show {fmt(prior)}.{partial}", prior, pp)
    return Finding(sku, channel, title, price, ca, mrp, FINE,
                   f"'Was {fmt(ca)}' matches the lowest price in the 30 days before {start:%d %b}."
                   f"{partial}", None, pp)




def precheck(entries: list[dict], planned, starts_on: dt.date, tolerance: int = 0) -> list[Finding]:
    """Check a planned sale before it goes live: each planned observation (price + 'was' price)
    against the prior price for a reduction announced on `starts_on`."""
    order = {INFLATED: 0, NEEDS_FIX: 1, FINE: 2, NO_DISCOUNT: 3}
    out = []
    for ob in planned:
        pp = prior_price(entries, ob.sku, ob.channel, starts_on)
        title = ob.title or next((e["title"] for e in reversed(history(entries, ob.sku, ob.channel)) if e.get("title")), "")
        f = classify(ob.sku, ob.channel, title, ob.price, ob.compare_at, ob.mrp, pp, starts_on, tolerance)
        if f.status == INFLATED or (f.status == NEEDS_FIX and pp.prior is not None and ob.price < pp.prior):
            f.suggested_compare_at = pp.prior
        out.append(f)
    return sorted(out, key=lambda f: (order[f.status], f.channel, f.sku))


def check_all(entries: list[dict], announced_on: dt.date | None = None, tolerance: int = 0) -> list[Finding]:
    order = {INFLATED: 0, NEEDS_FIX: 1, FINE: 2, NO_DISCOUNT: 3}
    found = [check_listing(entries, sku, ch, announced_on, tolerance)
             for (ch, sku) in latest_listings(entries)]
    return sorted(found, key=lambda f: (order[f.status], f.channel, f.sku))


def today_ist() -> dt.date:
    return dt.datetime.now(IST).date()
