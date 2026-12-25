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
    skips: dict = {}
    if args.shopify_json:
        obs = read_shopify_products_json(args.shopify_json, args.channel or "shopify", skips)
    elif args.shopify_csv:
        obs = read_shopify_export_csv(args.shopify_csv, args.channel or "shopify", skips)
    elif args.csv:
        obs = read_price_csv(args.csv, args.channel, skips=skips)
    else:
        raise SystemExit("Give one of --csv, --shopify-csv or --shopify-json")
    return _some(obs, skips)


def _some(obs, skips):
    """A nightly job must not look healthy while nothing is logged."""
    if skips.get("zero"):
        print(f"{skips['zero']} row(s) with a price of 0 (gifts, samples, replacements) were left out.")
    if skips.get("blank"):
        print(f"{skips['blank']} row(s) with no price were left out.")
    if not obs:
        raise ValueError("no prices found in this file, so nothing was logged. Check that it has a product code and a price on each row")
    return obs


def day(text, what) -> dt.date:
    try:
        d = dt.date.fromisoformat(text)
        if 2000 <= d.year <= 2100:
            return d
    except ValueError:
        pass
    raise ValueError(f"{what} must be a date like 2027-01-15, not {text!r}")


def rounding(args) -> int:
    t = args.tolerance_rupees
    if not 0 <= t < 1e6:
        raise ValueError("--tolerance-rupees must be a number of 0 or more")
    return int(round(t * 100))


def elsewhere(entries, sku, channel):
    """Channels where this product does have prices, for when it has none in the one asked about."""
    return sorted({e["channel"] for e in entries if e["sku"] == sku} - {channel})


def cmd_repair(args):
    n = ledger_from(args).repair()
    print(f"Moved an unfinished last line ({n} bytes) to ledger.broken, and wrote in the log that this was done. "
          "If prices were being recorded at that moment, record them again." if n else
          "Nothing to repair: the last line is complete.")


def cmd_record(args):
    obs = load(args)
    n = ledger_from(args).append(obs)
    print(f"Recorded {n} prices. Run this once a day (or after every price change).")


def cmd_backfill(args):
    skips: dict = {}
    if args.orders:
        obs = read_orders_csv(args.orders, args.channel, skips)
        label = "orders-backfill"
    else:
        obs = read_price_csv(args.csv, args.channel, backfill=True, skips=skips)
        label = "declared-backfill"
    n = ledger_from(args).append(_some(obs, skips), note="backfill")
    print(f"Added {n} past prices under channel '{obs[0].channel}', labelled '{SOURCES[label]}'. Reports always show them apart from live captures.")


def cmd_seal(args):
    e = ledger_from(args).seal_day()
    print(f"Seal {e['seq']} at {e['recorded_at']}:\n  {e['hash']}\n"
          + (f"  Merkle root {e['merkle_root']}\n" if e.get("merkle_root") else "") +
          "Copy this line somewhere outside this computer (email it to yourself or your CA). "
          "It proves the log up to now hasn't been rewritten.")


def cmd_proof(args):
    from . import merkle
    if args.check:
        with open(args.check, encoding="utf-8") as f:
            ok, why = merkle.check_proof(json.load(f))
        print(("OK: " if ok else "PROBLEM: ") + why)
        sys.exit(0 if ok else 2)
    led = ledger_from(args)
    if not led.verify()["ok"]:
        raise SystemExit("pricehawk: the log fails verify, so no proof can be trusted. Run pricehawk verify")
    entries = list(led.entries())
    size = None
    if args.seal:
        seal = next((e for e in entries if e.get("kind") == "seal" and e.get("seq") == args.seal), None)
        if not seal or not seal.get("merkle_root"):
            raise SystemExit(f"pricehawk: no seal {args.seal} with a Merkle root (seals made before this version have none)")
        size = seal["lines"]
    if args.seq:
        seq = args.seq
    else:
        hits = [e for e in entries[:size or len(entries)] if e.get("kind") == "price" and e.get("sku") == args.sku
                and (not args.channel or e.get("channel") == args.channel.strip().lower())]
        if not hits:
            raise SystemExit(f"pricehawk: no price line for {args.sku}")
        seq = hits[-1]["seq"]
    proof = merkle.make_proof(entries, seq, size)
    if args.seal:
        proof["seal"] = args.seal
    text = merkle.dumps(proof)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Proof for line {seq} written to {args.out}. Share it with the root {proof['root'][:16]}…; "
              "anyone can check it with: pricehawk proof --check FILE")
    else:
        print(text)


def cmd_verify(args):
    r = ledger_from(args).verify()
    if r["ok"]:
        print(f"OK: {r['lines']} lines, chain intact{' and key-signed' if r['signed'] else ''}. Head {r['head'][:16]}…")
    else:
        cut = len(r["problems"]) == 1 and "pricehawk repair" in r["problems"][0]
        print("The log is sound except for its last line:" if cut else "PROBLEM: the log was changed after it was written:")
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
    on = day(args.announced, "--announced") if args.announced else None
    found = check_all(entries, on, tolerance=rounding(args))
    counts = {s: sum(f.status == s for f in found) for s in (INFLATED, NEEDS_FIX, FINE, NO_DISCOUNT)}
    print(f"{len(found)} listings: {counts[INFLATED]} inflated, {counts[NEEDS_FIX]} need a fix, "
          f"{counts[FINE]} fine, {counts[NO_DISCOUNT]} with no discount shown.\n")
    for f in found:
        if f.status == NO_DISCOUNT and not args.all:
            continue
        print(f"[{f.status.upper()}] {f.channel}/{f.sku} {f.title[:50]}\n    price {fmt(f.price)}, "
              f"shown as was {fmt(f.compare_at)}\n    {f.reason}")
        other = elsewhere(entries, f.sku, f.channel) if f.prior and f.prior.prior is None else []
        if other:
            print(f"    Note: {f.sku} does have prices under channel {', '.join(other)}. If it's the same shop, backfill again "
                  f"with --channel {f.channel}.")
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
    starts = day(args.starts, "--starts")
    found = precheck(entries, planned, starts, tolerance=rounding(args))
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
    on = day(args.on, "--on") if args.on else today_ist()
    have = elsewhere(entries, args.sku, None)
    channel = args.channel.strip().lower() if args.channel else have[0] if len(have) == 1 else "store"
    pp = prior_price(entries, args.sku, channel, on)
    print(f"{channel}/{args.sku}: prior price for a reduction announced on {on:%d %b %Y} is "
          f"{fmt(pp.prior)}\n  window {pp.window_start:%d %b} to {pp.window_end:%d %b}; {pp.coverage_note}")
    other = elsewhere(entries, args.sku, channel)
    if pp.prior is None and other:
        print(f"  {args.sku} does have prices under channel {', '.join(other)}: add --channel {other[0]}")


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

    pf = sub.add_parser("proof", help="prove one price line is in the log without sharing the rest (Merkle proof)")
    pf.add_argument("sku", nargs="?", help="the SKU (its latest price line is used, unless --seq)")
    pf.add_argument("--seq", type=int, help="a line number in the log")
    pf.add_argument("--channel")
    pf.add_argument("--seal", type=int, help="prove against this seal's root (the one you copied elsewhere)")
    pf.add_argument("--out", help="write the proof to this JSON file")
    pf.add_argument("--check", metavar="PROOF.json", help="check a proof file someone gave you")
    pf.set_defaults(fn=cmd_proof)

    rp = sub.add_parser("repair", help="set aside a last log line that a power cut left unfinished")
    rp.set_defaults(fn=cmd_repair)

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
    except OSError as exc:
        raise SystemExit(f"pricehawk: {exc.strerror or exc}: {exc.filename or ''}".rstrip(": "))
    except (ValueError, ArithmeticError) as exc:
        raise SystemExit(f"pricehawk: {exc}")


if __name__ == "__main__":
    main()
