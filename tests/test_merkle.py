import hashlib
import json

import pytest

from pricehawk import merkle
from pricehawk.cli import main
from pricehawk.ledger import Ledger, Observation


def test_every_leaf_of_every_size_proves():
    for n in range(1, 34):
        leaves = [hashlib.sha256(bytes([i])).digest() for i in range(n)]
        r = merkle.root(leaves)
        for m in range(n):
            p = merkle.path(m, leaves)
            assert merkle.verify(m, n, leaves[m], p, r)
            assert not merkle.verify(m, n, leaves[(m + 1) % n], p, r) or n == 1


def test_rfc6962_shapes():
    a, b = merkle.leaf_hash("00" * 32), merkle.leaf_hash("11" * 32)
    assert merkle.root([a]) == a
    assert merkle.root([a, b]) == hashlib.sha256(b"\x01" + a + b).digest()


@pytest.fixture
def led(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", key=b"")
    led.append([Observation(sku=f"K{i}", price=(100 + i) * 100) for i in range(7)])
    return led


def test_seal_carries_root_and_proof_checks(led, tmp_path):
    seal = led.seal_day()
    entries = list(led.entries())
    assert seal["merkle_root"] == merkle.root([merkle.leaf_hash(e["hash"]) for e in entries[:7]]).hex()
    proof = merkle.make_proof(entries, 3, size=seal["lines"])
    assert proof["root"] == seal["merkle_root"]
    assert merkle.check_proof(proof)[0]
    bad = json.loads(json.dumps(proof))
    bad["entry"]["price"] += 100
    ok, why = merkle.check_proof(bad)
    assert not ok and "changed" in why
    assert led.verify()["ok"] and led.verify()["seals"][0]["merkle_root"] == seal["merkle_root"]


def test_cli_proof_round_trip(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PRICEHAWK_KEY", raising=False)
    led = Ledger(tmp_path / "ledger.jsonl")
    led.append([Observation(sku=f"K{i}", price=(100 + i) * 100) for i in range(7)])
    main(["--home", str(tmp_path), "seal"])
    out = tmp_path / "p.json"
    main(["--home", str(tmp_path), "proof", "K4", "--seal", "8", "--out", str(out)])
    proof = json.loads(out.read_text())
    assert proof["entry"]["sku"] == "K4" and proof["tree_size"] == 7 and proof["seal"] == 8
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        main(["proof", "--check", str(out)])
    assert e.value.code == 0 and "OK" in capsys.readouterr().out
    proof["entry"]["price"] = 1
    out.write_text(json.dumps(proof))
    with pytest.raises(SystemExit) as e:
        main(["proof", "--check", str(out)])
    assert e.value.code == 2
