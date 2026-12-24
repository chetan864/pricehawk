"""One test per edge case found by Jhon Doe, our AI test agent (Dec 2026)."""
import datetime as dt
import json

import pytest

from pricehawk import cli
from pricehawk.ledger import Ledger, Observation
from pricehawk.money import to_paise

TODAY = dt.date.today()


def run(tmp_path, *a):
    try:
        cli.main(["--home", str(tmp_path / "home"), *map(str, a)])
        return 0
    except SystemExit as e:
        return e.code or 0


def orders(tmp_path, lines, head="Created at,Lineitem sku,Lineitem price"):
    p = tmp_path / "orders.csv"
    p.write_text(head + "\n" + "\n".join(lines) + "\n")
    return p


def shopify(tmp_path, price="399", was="499"):
    p = tmp_path / "products.csv"
    p.write_text(f"Handle,Title,Variant SKU,Variant Price,Variant Compare At Price\ntee,Tee,TEE-RED,{price},{was}\n")
    return p


def test_the_readme_steps_join_up_and_gifts_do_not_count(tmp_path, capsys):
    lines = [f"{TODAY - dt.timedelta(days=d)} 10:00:00 +0530,TEE-RED,499" for d in range(1, 40)] + [f"{TODAY - dt.timedelta(days=14)} 11:00:00 +0530,TEE-RED,0.00"]
    assert run(tmp_path, "backfill", "--orders", orders(tmp_path, lines)) == 0
    assert "1 row(s) with a price of 0" in capsys.readouterr().out
    assert run(tmp_path, "record", "--shopify-csv", shopify(tmp_path)) == 0 and run(tmp_path, "check") == 0
    out = capsys.readouterr().out
    assert "1 listings: 0 inflated, 0 need a fix, 1 fine" in out


def test_history_under_another_channel_is_pointed_out(tmp_path, capsys):
    run(tmp_path, "backfill", "--orders", orders(tmp_path, [f"{TODAY - dt.timedelta(days=5)},TEE-RED,499"]), "--channel", "Store")
    run(tmp_path, "record", "--shopify-csv", shopify(tmp_path))
    run(tmp_path, "check")
    assert "under channel store" in capsys.readouterr().out


def test_a_price_that_went_back_up_the_same_day(tmp_path, capsys):
    p = orders(tmp_path, ["2026-11-01 18:00:00 +0530,S,500", "2026-11-01 10:00:00 +0530,S,500", "2026-11-01 12:00:00 +0530,S,300"])
    run(tmp_path, "backfill", "--orders", p)
    run(tmp_path, "prior", "S", "--on", "2026-12-20")
    assert "₹500" in capsys.readouterr().out


@pytest.mark.parametrize("price", [-5, 0, int("1" + "0" * 400), 100_000_001])
def test_the_log_refuses_absurd_prices(tmp_path, price):
    led = Ledger(tmp_path / "l.jsonl")
    with pytest.raises(ValueError):
        led.append([Observation("A", to_paise(price))])
    with pytest.raises(ValueError):
        led.append([Observation("A", price * 100)])
    assert not led.path.exists() or not led.path.read_text()


def test_a_cut_line_can_be_repaired_and_the_repair_is_on_record(tmp_path, capsys):
    led = Ledger(tmp_path / "home" / "ledger.jsonl")
    led.append([Observation("A", 100), Observation("B", 200)])
    whole = led.path.read_bytes()
    led.path.write_bytes(whole[:-30])
    assert run(tmp_path, "verify") == 2 and "sound except" in capsys.readouterr().out
    assert "pricehawk repair" in str(run(tmp_path, "check"))
    assert run(tmp_path, "repair") == 0 and led.verify()["ok"] and [e["sku"] for e in led.prices()] == ["A"]
    assert json.loads(led.path.read_text().splitlines()[-1])["kind"] == "repair" and (tmp_path / "home" / "ledger.broken").exists()
    before = led.path.read_bytes()
    assert run(tmp_path, "repair") == 0 and led.path.read_bytes() == before
    led.path.write_bytes(before.replace(b'"price": 100', b'"price": 900') + b"\n\n")          # repair never hides a change
    run(tmp_path, "repair")
    assert not led.verify()["ok"]


def test_blank_last_line_and_missing_line_end(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    led.append([Observation("A", 100)])
    led.path.write_bytes(led.path.read_bytes() + b"\n  \n")
    led.append([Observation("B", 100)])
    led.path.write_bytes(led.path.read_bytes().rstrip(b"\n"))
    led.append([Observation("C", 100)])
    assert led.verify()["ok"] and len(led.prices()) == 3


@pytest.mark.parametrize("text", ["1.299,00", "12,34", "1,2345", "NaN", "Infinity", "1e400", "abc"])
def test_unclear_prices_are_refused(text):
    with pytest.raises(ValueError):
        to_paise(text)


@pytest.mark.parametrize("text,paise", [("1299/-", 129900), ("Rs. 1,299/-", 129900), ("12,99,000", 129900000), ("1,299,000.50", 129900050), (0, 0)])
def test_usual_prices_are_read(text, paise):
    assert to_paise(text) == paise


@pytest.mark.parametrize("head", ["Handle,Title\ntee,Tee\n", "Handle,Variant Price\ntee,\n"])
def test_nothing_logged_is_not_a_success(tmp_path, head):
    p = tmp_path / "p.csv"
    p.write_text(head)
    assert isinstance(run(tmp_path, "record", "--shopify-csv", p), str)


@pytest.mark.parametrize("text,enc,says", [("sku,price\nA,10\nB,NaN\n", "utf-8", "row 3"), ("sku,price,was price\nA,10,n/a\n", "utf-8", "row 2")])
def test_mistakes_name_the_row(tmp_path, text, enc, says):
    p = tmp_path / "p.csv"
    p.write_bytes(text.encode(enc))
    assert says in run(tmp_path, "record", "--csv", p)


def test_other_slips(tmp_path):
    p = tmp_path / "p.csv"
    p.write_bytes("sku\tprice\nA\t10\n".encode("utf-16"))
    assert run(tmp_path, "record", "--csv", p) == 0
    p.write_bytes(b"sku,price\n\xe9,10\n")
    assert "CSV UTF-8" in run(tmp_path, "record", "--csv", p)
    j = tmp_path / "p.json"
    for bad in ("null", "[1]", "{"):
        j.write_text(bad)
        assert isinstance(run(tmp_path, "record", "--shopify-json", j), str)
    assert isinstance(run(tmp_path, "record", "--csv", tmp_path), str)
    assert "2027-01-15" in run(tmp_path, "prior", "A", "--on", "0001-01-01")
    assert Observation("A", 1, channel="Amazon").key() == Observation("A", 1, channel="amazon ").key()
