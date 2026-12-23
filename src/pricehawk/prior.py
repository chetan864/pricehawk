"""India's prior price: the lowest price in the 30 days before a price reduction is announced.

Source: Consumer Protection (E-Commerce) (Amendment) Rules, 2026, G.S.R. 789(E) of
9 Sep 2026, in force 1 Jan 2027. The Explanation defines prior price as "the lowest
price of a good or service thirty days prior to the announcement of price reduction".

How PriceHawk reads that, and where the rule is silent (shown in every report):
  * The window is the 30 calendar days (Indian time) before the day the reduction
    was announced. The announcement day itself is not in the window.
  * A price counts for every day it was in effect. A price seen before the window
    and not changed since counts as in effect on the window's first day.
  * Prices from a previous sale inside the window count too; the rule makes no
    exception for them.
  * The rule says nothing about products on sale for fewer than 30 days. PriceHawk
    then reports the lowest price since the product's first record and marks it.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from .ledger import IST, LIVE_SOURCES, ist_date, parse_ts

WINDOW_DAYS = 30


@dataclass
class PriorPrice:
    sku: str
    channel: str
    announced_on: dt.date
    window_start: dt.date
    window_end: dt.date  # inclusive, = announced_on - 1 day
    prior: int | None  # paise
    lowest_seen_on: dt.date | None
    days_known: int  # window days with a known price in effect
    days_observed: int  # window days with a record made that day
    live_days: int  # window days covered by live captures (not backfill)
    evidence: list[dict] = field(default_factory=list)  # ledger lines used

    @property
    def complete(self) -> bool:
        return self.days_known >= WINDOW_DAYS

    @property
    def coverage_note(self) -> str:
        if self.prior is None:
            return "No price recorded in or before the 30-day window."
        if self.complete:
            if self.live_days >= WINDOW_DAYS:
                return "Full 30 days, all from live captures."
            return f"Full 30 days ({self.live_days} from live captures, the rest from backfill)."
        return (f"Only {self.days_known} of 30 days known. The rule doesn't say what to do for "
                "shorter histories, so this is the lowest price since the first record.")


def _key(e: dict) -> tuple:
    return (parse_ts(e["effective_at"]), e["seq"])


def history(entries: list[dict], sku: str, channel: str) -> list[dict]:
    return sorted((e for e in entries if e.get("sku") == sku and e.get("channel") == channel), key=_key)


def sale_start(hist: list[dict]) -> dt.date | None:
    """Day the current strike-through run began: walk back while a 'was' price was shown."""
    start = None
    for e in reversed(hist):
        ca = e.get("compare_at")
        if ca is not None and ca > e["price"]:
            start = ist_date(e["effective_at"])
        else:
            break
    return start


def prior_price(entries: list[dict], sku: str, channel: str, announced_on: dt.date) -> PriorPrice:
    hist = history(entries, sku, channel)
    w_end = announced_on - dt.timedelta(days=1)
    w_start = announced_on - dt.timedelta(days=WINDOW_DAYS)
    # price in effect per window day: carry the last known price forward
    by_day: dict[dt.date, list[dict]] = {}
    for e in hist:
        by_day.setdefault(ist_date(e["effective_at"]), []).append(e)
    carried: dict | None = None
    for e in hist:
        if ist_date(e["effective_at"]) < w_start:
            carried = e
    lowest, lowest_on, used = None, None, []
    known = observed = live = 0
    day = w_start
    while day <= w_end:
        todays = by_day.get(day, [])
        in_effect = ([carried] if carried else []) + todays  # price at start of day + changes during it
        if in_effect:
            known += 1
            if todays:
                observed += 1
            if any(x["source"] in LIVE_SOURCES for x in todays) or (
                    not todays and carried and carried["source"] in LIVE_SOURCES):
                live += 1
            for x in in_effect:
                if lowest is None or x["price"] < lowest:
                    lowest, lowest_on = x["price"], day
                if x not in used:
                    used.append(x)
            carried = todays[-1] if todays else carried
        day += dt.timedelta(days=1)
    return PriorPrice(sku, channel, announced_on, w_start, w_end, lowest, lowest_on,
                      known, observed, live, used)
