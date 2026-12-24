import datetime as dt
import json

import pytest

from pricehawk.check import FINE, INFLATED, NEEDS_FIX, NO_DISCOUNT, check_all, check_listing
from pricehawk.ledger import Ledger, Observation
from pricehawk.money import fmt, to_paise
from pricehawk.prior import prior_price
from pricehawk.readers import read_orders_csv, read_price_csv, read_shopify_export_csv, read_shopify_products_json
from pricehawk.safecsv import cell


BASE = (dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))) - dt.timedelta(days=70)).replace(hour=10, minute=0, second=0, microsecond=0)


def day(d):
    return BASE + dt.timedelta(days=d)


def ob(sku, price, d, ca=None, src="declared-backfill", mrp=None):
    return Observation(sku=sku, price=price * 100, compare_at=ca * 100 if ca else None, mrp=mrp * 100 if mrp else None,
                       effective_at=day(d).isoformat(), source=src, title="Kurta")


@pytest.fixture
def led(tmp_path):
    return Ledger(tmp_path / "l.jsonl", key=b"")


def test_money():
    assert to_paise("₹1,299.50") == 129950
    assert to_paise("Rs. 999") == 99900
    assert to_paise("") is None
    assert fmt(12345678) == "₹1,23,456.78"
    assert fmt(99900) == "₹999"


def test_chain_detects_edit_delete_and_key(tmp_path):
    l = Ledger(tmp_path / "l.jsonl", key=b"secret")
    l.append([ob("A", 100, 0), ob("A", 90, 1), ob("A", 95, 2)])
    l.seal_day()
    assert l.verify()["ok"]
    lines = (tmp_path / "l.jsonl").read_text().splitlines()
    e = json.loads(lines[1]); e["price"] = 5000
    (tmp_path / "l.jsonl").write_text("\n".join([lines[0], json.dumps(e)] + lines[2:]) + "\n")
    r = l.verify()
    assert not r["ok"] and any("changed" in p for p in r["problems"])
    (tmp_path / "l.jsonl").write_text("\n".join([lines[0]] + lines[2:]) + "\n")
    assert not l.verify()["ok"]
    # someone without the key rewrites the whole file consistently: the key catches it
    (tmp_path / "l.jsonl").unlink()
    Ledger(tmp_path / "l.jsonl", key=b"forger").append([ob("A", 1, 0)])
    assert not l.verify()["ok"]


def test_prior_is_lowest_in_30_days_before_announcement(led):
    led.append([ob("A", 1000, 0), ob("A", 800, 5), ob("A", 1000, 6), ob("A", 700, 40)])
    pp = prior_price(led.prices(), "A", "store", day(35).date())
    assert pp.prior == 80000  # day 5 is inside 5..34
    assert pp.days_known == 30 and pp.complete
    pp2 = prior_price(led.prices(), "A", "store", day(37).date())
    assert pp2.prior == 100000  # window 7..36 only has the carried 1000


def test_carry_forward_from_before_window(led):
    led.append([ob("A", 500, 0)])
    pp = prior_price(led.prices(), "A", "store", day(60).date())
    assert pp.prior == 50000 and pp.days_known == 30


def test_short_history_is_marked(led):
    led.append([ob("A", 500, 20)])
    pp = prior_price(led.prices(), "A", "store", day(30).date())
    assert pp.prior == 50000 and not pp.complete and pp.days_known == 10


def test_check_buckets(led):
    rows = []
    for d in range(31):
        rows += [ob("FINE", 1000, d), ob("INFL", 1000, d), ob("MRP", 1000, d), ob("NOTRED", 800, d),
                 ob("NONE", 500, d)]
    rows += [ob("FINE", 900, 31, ca=1000, src="csv"), ob("INFL", 900, 31, ca=1500, src="csv"),
             ob("MRP", 900, 31, ca=2000, mrp=2000, src="csv"), ob("NOTRED", 900, 31, ca=1200, src="csv"),
             ob("NONE", 500, 31, src="csv"), ob("NEW", 300, 31, ca=400, src="csv")]
    led.append(rows)
    got = {f.sku: f for f in check_all(led.prices())}
    assert got["FINE"].status == FINE
    assert got["INFL"].status == INFLATED and got["INFL"].suggested_compare_at == 100000
    assert got["MRP"].status == INFLATED and "MRP" in got["MRP"].reason
    assert got["NOTRED"].status == NEEDS_FIX
    assert got["NONE"].status == NO_DISCOUNT
    assert got["NEW"].status == NEEDS_FIX and got["NEW"].prior.prior is None


def test_sale_start_excludes_sale_days(led):
    # 1000 for a month, then sale at 700 with 'was 1000' for 10 days: prior stays 1000
    rows = [ob("A", 1000, d) for d in range(30)] + [ob("A", 700, d, ca=1000) for d in range(30, 40)]
    led.append(rows)
    f = check_listing(led.prices(), "A", "store")
    assert f.status == FINE and f.prior.announced_on == day(30).date()


def test_readers(tmp_path):
    p = tmp_path / "p.csv"
    p.write_text("SKU,Product Name,Selling Price,MRP,Was Price\nK1,Kurta,\"1,299\",1999,1999\nK2,=HYPERLINK(1),500,,\n")
    obs = read_price_csv(p)
    assert obs[0].price == 129900 and obs[0].compare_at == 199900 and obs[0].mrp == 199900
    assert cell(obs[1].title).startswith("'")
    s = tmp_path / "s.csv"
    s.write_text("Handle,Title,Option1 Value,Variant SKU,Variant Price,Variant Compare At Price\n"
                 "kurta,Cotton Kurta,S,KS,999.00,1299.00\nkurta,,M,,999.00,\n")
    obs = read_shopify_export_csv(s)
    assert [o.sku for o in obs] == ["KS", "kurta/M"] and obs[0].compare_at == 129900 and "Cotton" in obs[1].title
    j = tmp_path / "p.json"
    j.write_text(json.dumps({"products": [{"title": "Mug", "handle": "mug", "variants": [
        {"sku": "M1", "price": "349.00", "compare_at_price": None, "title": "Default Title"}]}]}))
    assert read_shopify_products_json(j)[0].price == 34900
    o = tmp_path / "o.csv"
    o.write_text("Name,Created at,Lineitem name,Lineitem sku,Lineitem price\n"
                 "#1001,2026-12-01 10:22:33 +0530,Kurta - S,KS,899.00\n#1002,2026-12-01 18:00:00 +0530,Kurta - S,KS,899.00\n")
    back = read_orders_csv(o)
    assert len(back) == 1 and back[0].source == "orders-backfill"


def test_precheck(led):
    from pricehawk.check import precheck
    led.append([ob("A", 1000, d) for d in range(30)] + [ob("A", 850, 12)])
    planned = [Observation(sku="A", price=79900, compare_at=100000, channel="store")]
    f = precheck(led.prices(), planned, day(31).date())[0]
    assert f.status == INFLATED and f.suggested_compare_at == 85000


def test_future_dates_refused(led):
    with pytest.raises(ValueError):
        led.append([ob("A", 1, 200)])


WRITER = """
import sys
from pricehawk.ledger import Ledger, Observation
led = Ledger(sys.argv[1])
for i in range(40):
    led.append([Observation(sku=f"{sys.argv[2]}-{i}-{j}", price=100) for j in range(3)])
"""


def test_two_programs_can_write_at_once(tmp_path):
    """Four separate programs, 480 prices, while a fifth keeps checking: the chain never breaks."""
    import subprocess
    import sys
    from pricehawk.ledger import Ledger
    led = Ledger(tmp_path / "ledger.jsonl")
    ps = [subprocess.Popen([sys.executable, "-c", WRITER, str(led.path), str(n)]) for n in range(4)]
    while any(p.poll() is None for p in ps):
        assert led.verify()["problems"] == []
    assert [p.returncode for p in ps] == [0] * 4
    r = led.verify()
    assert r["ok"] and r["lines"] == 480


def test_a_bad_price_writes_none_of_the_batch(tmp_path):
    from pricehawk.ledger import Ledger, Observation
    led = Ledger(tmp_path / "ledger.jsonl")
    with pytest.raises(ValueError):
        led.append([Observation(sku="A", price=1), Observation(sku="", price=1)])
    assert led.verify()["lines"] == 0
