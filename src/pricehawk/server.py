"""`pricehawk api`: record prices and check discounts from your store or ERP, over an HTTP API you run yourself. Prices are in rupees."""
from __future__ import annotations

import datetime as dt
import threading

from . import __version__
from .apihost import ApiError, Route, add_arguments, need, rows, serve
from .check import FINE, INFLATED, NEEDS_FIX, NO_DISCOUNT, check_all, precheck, today_ist
from .ledger import Observation
from .money import to_paise
from .prior import prior_price

MONEY = ("price", "compare_at", "mrp", "suggested_compare_at", "prior_price")


def _rupees(p):
    return None if p is None else p / 100


def _day(text, what):
    try:
        d = dt.date.fromisoformat(str(text))
        if not 2000 <= d.year <= 2100:
            raise ValueError
        return d
    except ValueError:
        raise ApiError(400, f"'{what}' must be a date like 2027-01-15") from None


def _observations(body):
    out = []
    for i, r in enumerate(rows(body, "prices"), 1):
        sku = str(r.get("sku") or "").strip()
        price = to_paise(r.get("price"))
        if not sku or not price:
            raise ApiError(400, f"price {i} needs a sku and a price above 0")
        out.append(Observation(sku=sku, price=price, compare_at=to_paise(r.get("compare_at")) or None, mrp=to_paise(r.get("mrp")) or None,
                               title=str(r.get("title") or "")[:500], channel=str(r.get("channel") or "store")[:100]))
    return out


def _found(found):
    return {"counts": {s: sum(f.status == s for f in found) for s in (INFLATED, NEEDS_FIX, FINE, NO_DISCOUNT)},
            "listings": [{k: _rupees(v) if k in MONEY else v for k, v in f.as_dict().items()} for f in found]}


def routes(ledger):
    lock = threading.Lock()              # one writer at a time on every system, Windows included

    def record(body, q):
        obs = _observations(body)
        with lock:
            return {"recorded": ledger.append(obs)}

    def check(body, q):
        return _found(check_all(ledger.prices(), _day(q["announced"], "announced") if q.get("announced") else None))

    def planned(body, q):
        return _found(precheck(ledger.prices(), _observations(body), _day(need(body, "starts", str, "the sale's first day"), "starts")))

    def prior(body, q):
        if not q.get("sku"):
            raise ApiError(400, "'sku' is needed, for example /v1/prior?sku=TSHIRT-RED")
        ch, on = (q.get("channel") or "store").strip().lower(), _day(q["on"], "on") if q.get("on") else today_ist()
        p = prior_price(ledger.prices(), q["sku"], ch, on)
        return {"sku": q["sku"], "channel": ch, "announced_on": on.isoformat(), "prior_price": _rupees(p.prior),
                "window": [p.window_start.isoformat(), p.window_end.isoformat()], "coverage": p.coverage_note}

    def verify(body, q):
        return ledger.verify()

    return [
        Route("POST", "/v1/prices", "Log the prices your store shows now", record,
              {"prices": [{"sku": "TSHIRT-RED", "price": 499, "compare_at": 999, "mrp": 1299, "title": "Red T-shirt"}]}),
        Route("GET", "/v1/check", "Check every discount shown against the 30-day prior price", check,
              query={"announced": "the day the discount was announced, YYYY-MM-DD"}),
        Route("POST", "/v1/precheck", "Check a planned sale before it goes live", planned,
              {"starts": "2027-01-15", "prices": [{"sku": "TSHIRT-RED", "price": 399, "compare_at": 499}]}),
        Route("GET", "/v1/prior", "The legal 'was' price for one product", prior,
              query={"sku": "the product code", "channel": "default store", "on": "announcement day, YYYY-MM-DD"}),
        Route("GET", "/v1/verify", "Check that the price log hasn't been changed", verify),
    ]


def setup(sub, ledger_from):
    p = sub.add_parser("api", help="run an HTTP API on this computer, so your own systems can use PriceHawk")
    add_arguments(p, 8704)

    def run(a):
        code = serve("pricehawk", __version__, routes(ledger_from(a)), a, (ValueError,))
        if code:
            raise SystemExit(code)
    p.set_defaults(fn=run)
