"""Money is kept as whole paise (int) so sums and comparisons are exact."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_CLEAN = re.compile(r"(?i)(inr|rs\.?|₹|\s|,)")


def to_paise(value) -> int | None:
    """Parse '1,299.00', '₹1299', 'Rs. 1299', 1299, 1299.5 into paise. Blank -> None."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("not a price")
    if isinstance(value, int):
        return value * 100
    text = _CLEAN.sub("", str(value)).strip()
    if text in ("", "-", "null", "None"):
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not a price: {value!r}") from exc
    if amount < 0:
        raise ValueError(f"negative price: {value!r}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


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
