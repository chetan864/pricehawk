"""Prove one price line is in the log without handing over the whole log.

This is the Merkle tree that Google's Certificate Transparency and its Trillian log use
(RFC 6962 / RFC 9162): every line becomes a leaf, pairs of hashes are hashed up to one root,
and a short list of sibling hashes (an inclusion proof, about 20 hashes for a million lines)
lets anyone check that one line sits under that root.

Why a seller wants it: a marketplace, a buyer or a regulator asks "what was this item's price
on the 3rd?". The seller shares that one line and its proof, not the rest of the price list.
If the root matches a seal they copied somewhere else earlier, the line can't have been added
or changed afterwards. Everything is computed on the seller's machine."""
from __future__ import annotations

import hashlib
import json


def _h(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def leaf_hash(entry_hash_hex: str) -> bytes:
    """A leaf is a log line, by the SHA-256 the chain already gives it (0x00 prefix, as in RFC 6962)."""
    return _h(b"\x00" + bytes.fromhex(entry_hash_hex))


def _node(left: bytes, right: bytes) -> bytes:
    return _h(b"\x01" + left + right)


def _split(n: int) -> int:
    """Largest power of two smaller than n."""
    k = 1
    while k << 1 < n:
        k <<= 1
    return k


def root(leaves: list[bytes]) -> bytes:
    n = len(leaves)
    if n == 0:
        return _h(b"")
    if n == 1:
        return leaves[0]
    k = _split(n)
    return _node(root(leaves[:k]), root(leaves[k:]))


def path(m: int, leaves: list[bytes]) -> list[bytes]:
    """Audit path for leaf m (RFC 6962 section 2.1.1)."""
    n = len(leaves)
    if n <= 1:
        return []
    k = _split(n)
    if m < k:
        return path(m, leaves[:k]) + [root(leaves[k:])]
    return path(m - k, leaves[k:]) + [root(leaves[:k])]


def verify(index: int, size: int, leaf: bytes, proof: list[bytes], want_root: bytes) -> bool:
    """Check an inclusion proof (RFC 9162 section 2.1.3.2)."""
    if index >= size or index < 0:
        return False
    fn, sn, r = index, size - 1, leaf
    for p in proof:
        if sn == 0:
            return False
        if fn & 1 or fn == sn:
            r = _node(p, r)
            if not fn & 1:
                while not fn & 1 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = _node(r, p)
        fn >>= 1
        sn >>= 1
    return sn == 0 and r == want_root


def make_proof(entries: list[dict], seq: int, size: int | None = None) -> dict:
    """Proof that the line with this seq is in the first `size` lines of the log (default: all)."""
    size = size or len(entries)
    if not 1 <= size <= len(entries):
        raise ValueError(f"the log has {len(entries)} lines, so a tree of {size} can't be built")
    leaves = [leaf_hash(e["hash"]) for e in entries[:size]]
    idx = next((i for i, e in enumerate(entries[:size]) if e.get("seq") == seq), None)
    if idx is None:
        raise ValueError(f"line {seq} is not among the first {size} lines")
    e = entries[idx]
    body = {k: v for k, v in e.items() if k not in ("mac",)}
    return {"what": "PriceHawk inclusion proof (RFC 6962 Merkle tree)",
            "entry": body, "index": idx, "tree_size": size,
            "root": root(leaves).hex(), "path": [p.hex() for p in path(idx, leaves)]}


def check_proof(proof: dict) -> tuple[bool, str]:
    """Check a proof file on its own: the line's own hash, then the path up to the root."""
    from .ledger import canonical
    e = dict(proof["entry"])
    claimed = e.pop("hash", "")
    if hashlib.sha256(str(e.get("prev")).encode() + canonical(e)).hexdigest() != claimed:
        return False, "the price line was changed: it no longer matches its own hash"
    ok = verify(int(proof["index"]), int(proof["tree_size"]), leaf_hash(claimed),
                [bytes.fromhex(p) for p in proof["path"]], bytes.fromhex(proof["root"]))
    if not ok:
        return False, "the line is not under this root"
    return True, f"line {proof['entry'].get('seq')} is in the log of {proof['tree_size']} lines with root {proof['root'][:16]}…"


def dumps(proof: dict) -> str:
    return json.dumps(proof, indent=2, ensure_ascii=False)
