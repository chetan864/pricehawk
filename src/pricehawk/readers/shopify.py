"""Shopify shapes, read from files the seller exports. No store access here."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from ..ledger import Observation
from ..money import to_paise


def _variant_sku(product: dict, v: dict) -> str:
    if (v.get("sku") or "").strip():
        return v["sku"].strip()
    opts = "/".join(str(v.get(k)) for k in ("option1", "option2", "option3") if v.get(k) and v.get(k) != "Default Title")
    return f"{product.get('handle') or product.get('id')}" + (f"/{opts}" if opts else "")


def observations_from_products(products: list[dict], channel: str, source: str) -> list[Observation]:
    out = []
    for p in products:
        for v in p.get("variants", []):
            price = to_paise(v.get("price"))
            if price is None:
                continue
            title = p.get("title", "")
            if v.get("title") and v.get("title") != "Default Title":
                title = f"{title} - {v['title']}"
            out.append(Observation(sku=_variant_sku(p, v), price=price,
                                   compare_at=to_paise(v.get("compare_at_price")),
                                   title=title, channel=channel, source=source))
    return out


def read_shopify_products_json(path: str | Path, channel: str = "shopify") -> list[Observation]:
    """The Admin API products.json shape: {"products": [{"title", "handle", "variants": [...]}]}."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    products = data.get("products", data if isinstance(data, list) else [])
    return observations_from_products(products, channel, "shopify-file")


def read_shopify_export_csv(path: str | Path, channel: str = "shopify") -> list[Observation]:
    """Shopify admin > Products > Export (CSV). Title is only on a product's first row."""
    out, title = [], {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            handle = (row.get("Handle") or "").strip()
            if row.get("Title"):
                title[handle] = row["Title"].strip()
            price = to_paise(row.get("Variant Price"))
            if not handle or price is None:
                continue
            opts = "/".join(row.get(f"Option{i} Value", "") for i in (1, 2, 3)
                            if row.get(f"Option{i} Value") and row.get(f"Option{i} Value") != "Default Title")
            sku = (row.get("Variant SKU") or "").strip() or handle + (f"/{opts}" if opts else "")
            name = title.get(handle, handle) + (f" - {opts}" if opts else "")
            out.append(Observation(sku=sku, price=price, compare_at=to_paise(row.get("Variant Compare At Price")),
                                   title=name, channel=channel, source="shopify-file"))
    return out
