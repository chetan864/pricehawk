"""pricehawk command line. Everything runs on your machine; nothing is sent anywhere."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

from . import __version__
from .check import FINE, INFLATED, NEEDS_FIX, NO_DISCOUNT, check_all, precheck, today_ist
from .ledger import SOURCES, Ledger
from .money import fmt
from .prior import prior_price
from .readers import read_orders_csv, read_price_csv, read_shopify_export_csv, read_shopify_products_json
from .safecsv import write_rows

DEFAULT_HOME = "pricehawk-data"


def ledger_from(args) -> Ledger:
    home = Path(args.home or os.environ.get("PRICEHAWK_HOME") or DEFAULT_HOME)
    return Ledger(home / "ledger.jsonl")


def load(args):
    if args.shopify_json:
        return read_shopify_products_json(args.shopify_json, args.channel or "shopify")
    if args.shopify_csv:
        return read_shopify_export_csv(args.shopify_csv, args.channel or "shopify")
    if args.csv:
        return read_price_csv(args.csv, args.channel)
    raise SystemExit("Give one of --csv, --shopify-csv or --shopify-json")


def cmd_record(args):
    obs = load(args)
    n = ledger_from(args).append(obs)
    print(f"Recorded {n} prices. Run this once a day (or after every price change).")


def cmd_backfill(args):
    if args.orders:
        obs = read_orders_csv(args.orders, args.channel or "store")
        label = "orders-backfill"
    else:
        obs = read_price_csv(args.csv, args.channel, backfill=True)
        label = "declared-backfill"
    n = ledger_from(args).append(obs, note="backfill")
    print(f"Added {n} past prices, labelled '{SOURCES[label]}'. Reports always show them apart from live captures.")


def cmd_seal(args):
    e = ledger_from(args).seal_day()
    print(f"Seal {e['seq']} at {e['recorded_at']}:\n  {e['hash']}\n"
          "Copy this line somewhere outside this computer (email it to yourself or your CA). "
          "It proves the log up to now hasn't been rewritten.")


def cmd_verify(args):
    r = ledger_from(args).verify()
    if r["ok"]:
        print(f"OK: {r['lines']} lines, chain intact{' and key-signed' if r['signed'] else ''}. Head {r['head'][:16]}…")
    else:
        print("PROBLEM: the log was changed after it was written:")
        for p in r["problems"]:
            print("  -", p)
    if args.json:
        print(json.dumps(r, indent=2))
    sys.exit(0 if r["ok"] else 2)


def cmd_check(args):
    led = ledger_from(args)
    entries = led.prices()
    if not entries:
        raise SystemExit("No prices recorded yet. Start with: pricehawk record --csv prices.csv")
    on = dt.date.fromisoformat(args.announced) if args.announced else None
    found = check_all(entries, on, tolerance=int(round(args.tolerance_rupees * 100)))
    counts = {s: sum(f.status == s for f in found) for s in (INFLATED, NEEDS_FIX, FINE, NO_DISCOUNT)}
    print(f"{len(found)} listings: {counts[INFLATED]} inflated, {counts[NEEDS_FIX]} need a fix, "
          f"{counts[FINE]} fine, {counts[NO_DISCOUNT]} with no discount shown.\n")
    for f in found:
        if f.status == NO_DISCOUNT and not args.all:
            continue
        print(f"[{f.status.upper()}] {f.channel}/{f.sku} {f.title[:50]}\n    price {fmt(f.price)}, "
              f"shown as was {fmt(f.compare_at)}\n    {f.reason}")
    if args.csv_out:
        write_rows(args.csv_out,
                   ["status", "channel", "sku", "title", "price", "shown_was_price", "prior_price_30d",
                    "suggested_was_price", "reason"],
                   [[f.status, f.channel, f.sku, f.title, f.price / 100,
                     (f.compare_at or 0) / 100 if f.compare_at else "",
                     f.prior.prior / 100 if f.prior and f.prior.prior is not None else "",
                     f.suggested_compare_at / 100 if f.suggested_compare_at else "", f.reason] for f in found])
        print(f"\nWrote {args.csv_out}")
    if args.json:
        print(json.dumps([f.as_dict() for f in found], indent=2, ensure_ascii=False))
    sys.exit(1 if counts[INFLATED] and args.fail_on_inflated else 0)


def print_findings(found, show_all=False):
    counts = {s: sum(f.status == s for f in found) for s in (INFLATED, NEEDS_FIX, FINE, NO_DISCOUNT)}
    print(f"{len(found)} listings: {counts[INFLATED]} inflated, {counts[NEEDS_FIX]} need a fix, "
          f"{counts[FINE]} fine, {counts[NO_DISCOUNT]} with no discount shown.\n")
    for f in found:
        if f.status == NO_DISCOUNT and not show_all:
            continue
        print(f"[{f.status.upper()}] {f.channel}/{f.sku} {f.title[:50]}\n    price {fmt(f.price)}, "
              f"shown as was {fmt(f.compare_at)}\n    {f.reason}")
    return counts


def cmd_precheck(args):
    entries = ledger_from(args).prices()
    planned = load(args)
    starts = dt.date.fromisoformat(args.starts)
    found = precheck(entries, planned, starts, tolerance=int(round(args.tolerance_rupees * 100)))
    print(f"Planned sale starting {starts:%d %b %Y}, checked before it goes live:")
    counts = print_findings(found, args.all)
    if args.csv_out:
        write_rows(args.csv_out, ["status", "channel", "sku", "title", "planned_price", "planned_was_price",
                                  "prior_price_30d", "use_this_was_price", "reason"],
                   [[f.status, f.channel, f.sku, f.title, f.price / 100,
                     f.compare_at / 100 if f.compare_at else "",
                     f.prior.prior / 100 if f.prior and f.prior.prior is not None else "",
                     f.suggested_compare_at / 100 if f.suggested_compare_at else "", f.reason] for f in found])
        print(f"\nWrote {args.csv_out}")
    sys.exit(1 if counts[INFLATED] and args.fail_on_inflated else 0)


def cmd_prior(args):
    entries = ledger_from(args).prices()
    on = dt.date.fromisoformat(args.on) if args.on else today_ist()
    pp = prior_price(entries, args.sku, args.channel or "store", on)
    print(f"{args.channel or 'store'}/{args.sku}: prior price for a reduction announced on {on:%d %b %Y} is "
          f"{fmt(pp.prior)}\n  window {pp.window_start:%d %b} to {pp.window_end:%d %b}; {pp.coverage_note}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pricehawk", description=__doc__)
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--home", help=f"folder for the price log (default ./{DEFAULT_HOME} or $PRICEHAWK_HOME)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("record", help="log today's prices from a file")
    for p in (r,):
        p.add_argument("--csv", help="price list CSV (sku, price, compare_at_price/was price, mrp, title)")
        p.add_argument("--shopify-csv", help="Shopify Products > Export CSV")
        p.add_argument("--shopify-json", help="Shopify Admin API products.json")
        p.add_argument("--channel", help="store, amazon, flipkart, ... (default store/shopify)")
    r.set_defaults(fn=cmd_record)

    b = sub.add_parser("backfill", help="add past prices (labelled as backfill)")
    g = b.add_mutually_exclusive_group(required=True)
    g.add_argument("--orders", help="order export CSV (date, sku, unit price)")
    g.add_argument("--csv", help="past price list with a date column")
    b.add_argument("--channel")
    b.set_defaults(fn=cmd_backfill)

    s = sub.add_parser("seal", help="seal the log so far and print a hash to keep elsewhere")
    s.set_defaults(fn=cmd_seal)

    v = sub.add_parser("verify", help="check the log hasn't been changed")
    v.add_argument("--json", action="store_true")
    v.set_defaults(fn=cmd_verify)

    c = sub.add_parser("check", help="check every discount shown against the 30-day prior price")
    c.add_argument("--announced", help="treat every discount as announced on this date (YYYY-MM-DD)")
    c.add_argument("--tolerance-rupees", type=float, default=0.0, help="allow this much rounding (default 0)")
    c.add_argument("--all", action="store_true", help="also list items with no discount")
    c.add_argument("--csv-out", help="write findings to a CSV")
    c.add_argument("--json", action="store_true")
    c.add_argument("--fail-on-inflated", action="store_true", help="exit 1 if any inflated price (for scripts)")
    c.set_defaults(fn=cmd_check)

    q = sub.add_parser("precheck", help="check a planned sale file before it goes live")
    q.add_argument("--starts", required=True, help="sale start date YYYY-MM-DD")
    q.add_argument("--csv", help="planned prices CSV (sku, price, was price)")
    q.add_argument("--shopify-csv")
    q.add_argument("--shopify-json")
    q.add_argument("--channel")
    q.add_argument("--tolerance-rupees", type=float, default=0.0)
    q.add_argument("--all", action="store_true")
    q.add_argument("--csv-out")
    q.add_argument("--fail-on-inflated", action="store_true")
    q.set_defaults(fn=cmd_precheck)

    p = sub.add_parser("prior", help="prior price for one SKU")
    p.add_argument("sku")
    p.add_argument("--channel")
    p.add_argument("--on", help="announcement date YYYY-MM-DD (default today, Indian time)")
    p.set_defaults(fn=cmd_prior)

    from .server import setup as api_setup
    api_setup(sub, ledger_from)

    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"pricehawk: {exc}")


if __name__ == "__main__":
    main()
