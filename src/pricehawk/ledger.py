"""Append-only, hash-chained price log.

Every entry carries the SHA-256 of the previous entry, so changing, deleting or
reordering any past line breaks the chain and `verify()` says where. If the
seller sets PRICEHAWK_KEY, each entry also carries an HMAC that only holders of
that key can produce, so someone who rewrites the whole file cannot forge it.
Nothing here leaves the seller's machine.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

try:  # POSIX file lock; on Windows we fall back to no lock (single writer).
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

GENESIS = "0" * 64
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# Where a price came from. Live captures are evidence; backfills are labelled so a
# proof report never passes off reconstructed history as live capture.
SOURCES = {
    "csv": "price file upload (captured live)",
    "shopify-file": "Shopify product export (captured live)",
    "shopify-api": "Shopify store read (captured live)",
    "orders-backfill": "rebuilt from past orders (seller's order export)",
    "declared-backfill": "past price declared by the seller",
}
LIVE_SOURCES = {"csv", "shopify-file", "shopify-api"}


def canonical(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def parse_ts(text: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=IST)  # dates without a zone are Indian time
    return t


def ist_date(text: str) -> dt.date:
    return parse_ts(text).astimezone(IST).date()


@dataclass
class Observation:
    """One price seen for one listing (sku on a channel)."""
    sku: str
    price: int  # paise, the price the buyer pays
    compare_at: int | None = None  # paise, the struck-through 'was' price shown, if any
    mrp: int | None = None  # paise, MRP if known
    title: str = ""
    channel: str = "store"
    currency: str = "INR"
    effective_at: str | None = None  # ISO time the price was in effect; None = now
    source: str = "csv"

    def key(self) -> tuple[str, str]:
        return (self.channel, self.sku)


class TamperError(Exception):
    pass


class Ledger:
    def __init__(self, path: str | os.PathLike, key: bytes | None = None):
        self.path = Path(path)
        env = os.environ.get("PRICEHAWK_KEY")
        self.key = key if key is not None else (env.encode() if env else None)

    # ---------- writing ----------
    def _last(self) -> tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS
        with self.path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            step = min(size, 65536)
            while True:
                f.seek(size - step)
                lines = f.read(step).splitlines()
                if len(lines) > 1 or step == size:
                    last = json.loads(lines[-1])
                    return last["seq"], last["hash"]
                step = min(size, step * 2)

    def _seal(self, body: dict, prev: str) -> dict:
        body = dict(body, prev=prev)
        digest = hashlib.sha256(prev.encode() + canonical(body)).hexdigest()
        body["hash"] = digest
        if self.key:
            body["mac"] = hmac.new(self.key, digest.encode(), hashlib.sha256).hexdigest()
        return body

    def append(self, observations: Iterable[Observation], note: str = "") -> int:
        """Write observations as one batch. Returns how many lines were written."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        recorded = now_utc()
        count = 0
        with self.path.open("a", encoding="utf-8") as f:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX)
            try:
                seq, prev = self._last()
                for ob in observations:
                    if ob.source not in SOURCES:
                        raise ValueError(f"unknown source {ob.source}")
                    if not ob.sku:
                        raise ValueError("a price line has no SKU")
                    if ob.effective_at and parse_ts(ob.effective_at) > dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1):
                        raise ValueError(f"{ob.sku}: a price dated {ob.effective_at} is in the future")
                    seq += 1
                    body = {
                        "seq": seq,
                        "kind": "price",
                        "recorded_at": recorded,
                        "effective_at": ob.effective_at or recorded,
                        "sku": ob.sku,
                        "title": ob.title,
                        "channel": ob.channel,
                        "currency": ob.currency,
                        "price": ob.price,
                        "compare_at": ob.compare_at,
                        "mrp": ob.mrp,
                        "source": ob.source,
                    }
                    if note:
                        body["note"] = note
                    entry = self._seal(body, prev)
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    prev = entry["hash"]
                    count += 1
                f.flush()
                os.fsync(f.fileno())
            finally:
                if fcntl:
                    fcntl.flock(f, fcntl.LOCK_UN)
        return count

    def seal_day(self) -> dict:
        """Append a 'seal' line that commits to everything so far. Copy its hash somewhere
        you don't control alone (email it to yourself, your CA, a WhatsApp note): then even
        a full rewrite of the file can be caught."""
        with self.path.open("a", encoding="utf-8") as f:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX)
            try:
                seq, prev = self._last()
                entry = self._seal({"seq": seq + 1, "kind": "seal", "recorded_at": now_utc(), "lines": seq}, prev)
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            finally:
                if fcntl:
                    fcntl.flock(f, fcntl.LOCK_UN)
        return entry

    # ---------- reading ----------
    def entries(self) -> Iterator[dict]:
        if not self.path.exists():
            return
        with self.path.open(encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise TamperError(f"line {n} is not valid JSON") from exc

    def verify(self) -> dict:
        """Recompute the whole chain. Returns a summary; raises nothing."""
        prev, expected_seq, n = GENESIS, 1, 0
        seals: list[dict] = []
        problems: list[str] = []
        try:
            for e in self.entries():
                n += 1
                body = {k: v for k, v in e.items() if k not in ("hash", "mac")}
                if e.get("seq") != expected_seq:
                    problems.append(f"line {n}: sequence {e.get('seq')} where {expected_seq} was expected (a line was removed or moved)")
                if e.get("prev") != prev:
                    problems.append(f"line {n} (seq {e.get('seq')}): does not link to the line before it")
                digest = hashlib.sha256(str(e.get("prev")).encode() + canonical(body)).hexdigest()
                if digest != e.get("hash"):
                    problems.append(f"line {n} (seq {e.get('seq')}): contents were changed after it was written")
                if self.key:
                    want = hmac.new(self.key, str(e.get("hash")).encode(), hashlib.sha256).hexdigest()
                    if not hmac.compare_digest(want, str(e.get("mac", ""))):
                        problems.append(f"line {n} (seq {e.get('seq')}): key signature missing or wrong")
                if e.get("kind") == "seal":
                    seals.append({"seq": e["seq"], "at": e["recorded_at"], "hash": e["hash"]})
                prev = str(e.get("hash"))
                expected_seq = (e.get("seq") or expected_seq) + 1
                if len(problems) >= 50:
                    problems.append("stopped after 50 problems")
                    break
        except TamperError as exc:
            problems.append(str(exc))
        return {
            "ok": not problems,
            "lines": n,
            "head": prev,
            "signed": bool(self.key),
            "seals": seals,
            "problems": problems,
        }

    def prices(self) -> list[dict]:
        return [e for e in self.entries() if e.get("kind") == "price"]
