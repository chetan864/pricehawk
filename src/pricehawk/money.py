"""Money is kept as whole paise (int) so sums and comparisons are exact."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_CLEAN = re.compile(r"(?i)(inr|rs\.?|₹|\s|/-$)")
_GROUPED = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?")       # 1,299,000 or 12,99,000
MAX_RUPEES = 100_000_000                                                                     # 10 crore


def to_paise(value) -> int | None:
    """Parse '1,299.00', '₹1299', 'Rs. 1299/-', 1299, 1299.5 into paise. Blank -> None. The log can't be corrected later, so
    anything unclear is refused here: '1.299,00' would otherwise be read as 1.30."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("not a price")
    text = _CLEAN.sub("", str(value).strip())
    if text in ("", "-", "null", "None"):
        return None
    if "," in text:
        if not _GROUPED.fullmatch(text):
            raise ValueError(f"unclear price: {value!r}. Write it like 1299.00 or 1,299.00")
        text = text.replace(",", "")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not a price: {value!r}") from exc
    if not amount.is_finite():
        raise ValueError(f"not a price: {value!r}")
    if amount < 0:
        raise ValueError(f"negative price: {value!r}")
    if amount > MAX_RUPEES:
        raise ValueError(f"a price must be between 0.01 and 10 crore, not {str(value)[:40]}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def row_prices(row_no, where, **fields) -> dict:
    """Every money field of one row. A mistake names the file, the row and the field. An empty or zero 'was' price is no price."""
    out = {}
    for name, v in fields.items():
        try:
            out[name] = to_paise(v)
        except ValueError as exc:
            raise ValueError(f"{where} row {row_no}: {exc}" + ("" if name == "price" else f" ({name.replace('_', ' ')})")) from exc
        if name != "price" and not out[name]:
            out[name] = None
    return out


def fmt(paise: int | None, symbol: str = "₹") -> str:
    """Indian grouping: 123456789 paise -> ₹12,34,567.89"""
    if paise is None:
        return "-"
    rupees, p = divmod(int(paise), 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return f"{symbol}{s}" + (f".{p:02d}" if p else "")
