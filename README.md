# PriceHawk

[Website](https://chetan864.github.io/pricehawk/) · [How it works](https://chetan864.github.io/pricehawk/#how) · [The rule](https://chetan864.github.io/pricehawk/#rule) · [Runbooks](https://chetan864.github.io/pricehawk/runbooks.html) · [Plans](https://chetan864.github.io/pricehawk/#plans)

**Show every discount without fear of a fine.**

From 1 January 2027, any discount shown in India must show the *prior price*: the lowest price
of the 30 days before the discount was announced (Consumer Protection (E-Commerce) (Amendment)
Rules, 2026, G.S.R. 789(E)). Most stores strike through the MRP or an old list price instead.
PriceHawk keeps a record you can trust, works out the legal "was" price for every product, and
tells you which listings to fix before a sale goes live.

Runs on your computer. Reads only. Nothing is sent anywhere. No AI.

## Two minutes with the demo store

```bash
pip install pricehawk
python examples/make_demo.py
pricehawk backfill --orders demo-orders.csv        # rebuild the last 30+ days from orders
pricehawk record --csv demo-prices-today.csv       # today's prices, as shown on the site
pricehawk check                                    # fine / needs fix / inflated, with the right "was" price
pricehawk precheck --starts 2027-01-05 --csv demo-planned-sale.csv
pricehawk seal                                     # keep the printed hash somewhere else
pricehawk verify                                   # proves the log wasn't changed
```

## Everyday use

| Step | Command |
|---|---|
| Rebuild history from your Shopify order export | `pricehawk backfill --orders orders_export.csv` |
| Log today's prices (Shopify product export) | `pricehawk record --shopify-csv products_export.csv` |
| Log from a plain price list (any store, Amazon, Flipkart) | `pricehawk record --csv prices.csv --channel amazon` |
| Check what's live now | `pricehawk check --csv-out findings.csv` |
| Check a sale before it goes live | `pricehawk precheck --starts 2027-01-10 --csv planned.csv` |
| Prior price for one product | `pricehawk prior SKU123 --on 2027-01-10` |

A price list CSV needs `sku` and `price`; `was price` / `compare_at_price`, `mrp`, `title` and
`channel` are optional. Common header names (Selling Price, Variant SKU, Seller SKU, List Price…)
are recognised.

## How the log resists tampering

Every line holds the SHA-256 of the line before it, so editing, deleting or reordering any past
line breaks the chain and `pricehawk verify` names the line. Set `PRICEHAWK_KEY` to your own
secret and every line is also signed, so even a full rewrite can't be passed off. `pricehawk seal`
prints a hash to keep outside your computer (email it to yourself or your CA).

Prices rebuilt from orders or typed in later are labelled as backfill and are always shown apart
from live captures.

## Prove one price without sharing your whole price list

When a marketplace, a buyer or a regulator asks what an item cost on a given day, you don't want
to hand over every price you've ever set. Each `pricehawk seal` now also records a Merkle root,
the same kind of tree Google's Certificate Transparency logs use (RFC 6962). From it you can give
out one price line with a short proof:

```
pricehawk seal                                  # copy the Merkle root it prints somewhere outside this computer
pricehawk proof SKU-123 --seal 42 --out proof.json
pricehawk proof --check proof.json              # anyone can check it, with only that file
```

The check confirms the line wasn't changed and sits under that root. If the root matches the one
you copied out earlier, the line can't have been added or edited afterwards. Nothing leaves your
machine unless you send the proof yourself.

## How the prior price is worked out

* Window: the 30 calendar days (Indian time) before the day the discount was announced. A sale
  that has been running for a week keeps the window from before it started.
* Each price counts for every day it was in effect, including prices from an earlier sale.
* The rule is silent on products with less than 30 days of history. PriceHawk then uses the
  lowest price since the first record and says so.

## Use it from your own systems (API)

```
pricehawk api
```

This starts an open API on your own computer and prints its token. From any language:

```
curl http://127.0.0.1:8704/v1/precheck \
  -H "Authorization: Bearer YOUR-TOKEN" -H "Content-Type: application/json" \
  -d '{"starts": "2027-01-15", "prices": [{"sku": "TSHIRT-RED", "price": 399, "compare_at": 499}]}'
```

It listens only on your computer unless you choose otherwise. `/openapi.json` describes every call. With `--keys` each app gets
its own token, allowed calls, speed limit and end date. Long work can run in the background: send `Prefer: respond-async`.
[All the calls, a beginner guide and a runbook](https://chetan864.github.io/api.html#pricehawk)

## Limits

PriceHawk records prices; it can't prove what a shopper saw on screen, so keep screenshots of
sale pages too. It doesn't change anything in your store. It is a record-keeping aid, not legal
advice.

PriceHawk Pro adds a proof report (PDF and web) per product, a daily read-only Shopify sync and
a fix list.

Apache 2.0.
