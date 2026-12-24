"""Shopify shapes, read from files the seller exports. No store access here."""
from __future__ import annotations

import json
from ..ledger import Observation
from ..money import row_prices
from .csv_reader import open_text, skipped, table


def _variant_sku(product: dict, v: dict) -> str:
    if (v.get("sku") or "").strip():
        return v["sku"].strip()
    opts = "/".join(str(v.get(k)) for k in ("option1", "option2", "option3") if v.get(k) and v.get(k) != "Default Title")
    return f"{product.get('handle') or product.get('id')}" + (f"/{opts}" if opts else "")


def observations_from_products(products: list[dict], channel: str, source: str, skips: dict | None = None) -> list[Observation]:
    out = []
    if not isinstance(products, list) or not all(isinstance(p, dict) for p in products):
        raise ValueError('expected the Shopify shape {"products": [{"title": ..., "variants": [...]}]}')
    for n, p in enumerate(products, 1):
        for v in p.get("variants") or []:
            money = row_prices(n, "product", price=v.get("price"), compare_at=v.get("compare_at_price"))
            if not money["price"]:
                skipped(skips, money["price"])
                continue
            title = p.get("title", "")
            if v.get("title") and v.get("title") != "Default Title":
                title = f"{title} - {v['title']}"
            out.append(Observation(sku=_variant_sku(p, v), **money,
                                   title=title, channel=channel, source=source))
    return out


def read_shopify_products_json(path, channel: str = "shopify", skips: dict | None = None) -> list[Observation]:
    """The Admin API products.json shape: {"products": [{"title", "handle", "variants": [...]}]}."""
    try:
        data = json.loads(open_text(path).read())
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON ({exc.msg.lower()} at line {exc.lineno})") from None
    return observations_from_products(data.get("products") if isinstance(data, dict) else data, channel, "shopify-file", skips)


def read_shopify_export_csv(path, channel: str = "shopify", skips: dict | None = None) -> list[Observation]:
    """Shopify admin > Products > Export (CSV). Title is only on a product's first row."""
    out, title = [], {}
    with open_text(path) as f:
        reader = table(f)
        missing = [c for c in ("Handle", "Variant Price") if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: no {' or '.join(missing)} column. Use Shopify admin > Products > Export")
        for i, row in enumerate(reader, 2):
            handle = (row.get("Handle") or "").strip()
            if row.get("Title"):
                title[handle] = row["Title"].strip()
            if not handle:
                continue
            money = row_prices(i, path, price=row.get("Variant Price"), compare_at=row.get("Variant Compare At Price"))
            if not money["price"]:
                if money["price"] == 0:           # a blank one is just a row that holds another picture
                    skipped(skips, 0)
                continue
            opts = "/".join(row.get(f"Option{i} Value", "") for i in (1, 2, 3)
                            if row.get(f"Option{i} Value") and row.get(f"Option{i} Value") != "Default Title")
            sku = (row.get("Variant SKU") or "").strip() or handle + (f"/{opts}" if opts else "")
            name = title.get(handle, handle) + (f" - {opts}" if opts else "")
            out.append(Observation(sku=sku, **money,
                                   title=name, channel=channel, source="shopify-file"))
    return out
