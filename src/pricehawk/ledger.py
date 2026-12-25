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
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

from .money import MAX_RUPEES

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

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

    def __post_init__(self):
        self.channel = str(self.channel or "").strip().lower() or "store"        # 'Amazon' and 'amazon' are one channel

    def key(self) -> tuple[str, str]:
        return (self.channel, self.sku)


class TamperError(ValueError):
    pass


CUT = "wasn't finished, probably because the power went or the program was stopped. Run: pricehawk repair"


@contextmanager
def _locked(path: Path, wait: float = 60):
    """One program at a time, on every system, so two writers can't break the chain. The lock is a small file beside the log,
    and the system lets go of it by itself if a program stops part-way."""
    with open(path.with_name(path.name + ".lock"), "a+b") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        else:
            end = time.monotonic() + wait
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > end:
                        raise ValueError(f"{path.name} is in use by another program; try again in a moment") from None
                    time.sleep(0.05)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_UN)
            else:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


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
                block = f.read(step)
                lines = [x for x in block.split(b"\n") if x.strip()]
                if len(lines) > 1 or step == size:
                    if not lines:
                        return 0, GENESIS
                    try:
                        last = json.loads(lines[-1])
                        return last["seq"], last["hash"]
                    except (ValueError, KeyError, TypeError):
                        raise TamperError(f"the last line of {self.path} {CUT}") from None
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
        lines = []
        with _locked(self.path):
            seq, prev = self._last()
            for ob in observations:
                if ob.source not in SOURCES:
                    raise ValueError(f"unknown source {ob.source}")
                if not ob.sku:
                    raise ValueError("a price line has no SKU")
                for what, v in (("price", ob.price), ("was price", ob.compare_at), ("MRP", ob.mrp)):
                    if v is None and what != "price":
                        continue
                    if not isinstance(v, int) or not 1 <= v <= MAX_RUPEES * 100:      # this log can't be corrected later
                        raise ValueError(f"{ob.sku}: a {what} must be between 0.01 and 10 crore")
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
                    "channel": ob.channel.strip().lower(),
                    "currency": ob.currency,
                    "price": ob.price,
                    "compare_at": ob.compare_at,
                    "mrp": ob.mrp,
                    "source": ob.source,
                }
                if note:
                    body["note"] = note
                entry = self._seal(body, prev)
                lines.append(json.dumps(entry, ensure_ascii=False) + "\n")
                prev = entry["hash"]
            self._write(lines)
        return len(lines)

    def _write(self, lines: list[str]) -> None:
        """All of a batch or, if a line in it is wrong, none of it. Always the same line ending."""
        whole = True
        if self.path.exists() and self.path.stat().st_size:
            with self.path.open("rb") as f:
                f.seek(-1, 2)
                whole = f.read(1) == b"\n"
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(("" if whole or not lines else "\n") + "".join(lines))
            f.flush()
            os.fsync(f.fileno())

    def seal_day(self) -> dict:
        """Append a 'seal' line that commits to everything so far. Copy its hash somewhere
        you don't control alone (email it to yourself, your CA, a WhatsApp note): then even
        a full rewrite of the file can be caught."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from .merkle import leaf_hash, root
        with _locked(self.path):
            seq, prev = self._last()
            leaves = []
            for n, raw in enumerate(self.path.read_bytes().splitlines(), 1) if self.path.exists() else ():
                if raw.strip():          # read here, not via entries(): we already hold the lock
                    try:
                        leaves.append(leaf_hash(json.loads(raw)["hash"]))
                    except (ValueError, KeyError, TypeError):
                        raise TamperError(f"line {n} is not a valid log line; run pricehawk verify") from None
            entry = self._seal({"seq": seq + 1, "kind": "seal", "recorded_at": now_utc(), "lines": seq,
                                "merkle_root": root(leaves).hex()}, prev)
            self._write([json.dumps(entry, ensure_ascii=False) + "\n"])
        return entry

    def repair(self) -> int:
        """Set aside a last line that was cut off (a power cut, a full disk) and write in the log that this was done. Only an
        unfinished last line can be moved: anything else that is wrong stays, for verify to show. Returns the bytes moved."""
        if not self.path.exists():
            return 0
        with _locked(self.path):
            data = self.path.read_bytes()
            body = data.rstrip(b"\r\n \t")
            at = body.rfind(b"\n") + 1
            half = body[at:]
            try:
                if not half or isinstance(json.loads(half), dict):
                    return 0
            except ValueError:
                pass
            with self.path.with_name("ledger.broken").open("ab") as f:
                f.write(half + b"\n")
                f.flush()
                os.fsync(f.fileno())
            with self.path.open("r+b") as f:
                f.truncate(at)
            seq, prev = self._last()
            entry = self._seal({"seq": seq + 1, "kind": "repair", "recorded_at": now_utc(), "removed_bytes": len(half),
                                "removed_sha256": hashlib.sha256(half).hexdigest()}, prev)
            self._write([json.dumps(entry, ensure_ascii=False) + "\n"])
        return len(half)

    # ---------- reading ----------
    def _size(self) -> int:
        try:
            with _locked(self.path):
                return self.path.stat().st_size
        except PermissionError:                  # a read-only copy: nobody is writing to it
            return self.path.stat().st_size

    def entries(self) -> Iterator[dict]:
        if not self.path.exists():
            return
        with self.path.open("rb") as f:
            left = self._size()                  # stop where the log ended when we began, not in a line still being written
            for n, raw in enumerate(f, 1):
                if left <= 0:
                    return
                left -= len(raw)
                if not raw.strip():
                    continue
                try:
                    entry = json.loads(raw)
                    if not isinstance(entry, dict):
                        raise ValueError
                except ValueError as exc:
                    raise TamperError(f"line {n} {CUT}" if left <= 0 else f"line {n} is not valid JSON") from exc
                yield entry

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
                    seals.append({"seq": e["seq"], "at": e["recorded_at"], "hash": e["hash"],
                                  "merkle_root": e.get("merkle_root")})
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
        return [{**e, "channel": str(e.get("channel") or "store").strip().lower()} for e in self.entries() if e.get("kind") == "price"]
