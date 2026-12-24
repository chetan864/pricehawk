"""The private HTTP API: every call's own example works, and it stays shut to anyone without the token."""
import http.client
import json
import threading

import pytest
import pricehawk
from pricehawk import apihost, server

QUERY = {'/v1/prior': '?sku=TSHIRT-RED'}
TOKEN = "test-token-that-is-long-enough"
SKIP = ()          # examples that name something only the owner's machine has


@pytest.fixture
def api(tmp_path, monkeypatch):
    from pricehawk.ledger import Ledger
    routes = server.routes(Ledger(tmp_path / "ledger.jsonl"))
    httpd = apihost.make_server("pricehawk", pricehawk.__version__, routes, TOKEN, user_errors=(ValueError,))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method, path, body=None, token=TOKEN, raw=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=60)
        h = {"Authorization": "Bearer " + token, "Content-Type": "application/json", **(headers or {})}
        c.request(method, path, raw if raw is not None else json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        text = r.read().decode("utf-8")
        c.close()
        return r.status, json.loads(text)
    call.routes = routes
    yield call
    httpd.shutdown()
    httpd.server_close()


def test_every_example_works(api):
    for r in api.routes:
        if r.path in SKIP:
            continue
        status, data = api(r.method, r.path + QUERY.get(r.path, ""), r.example)
        assert status == 200, (r.path, data)
        assert "error" not in data


def test_nothing_works_without_the_token(api):
    for r in api.routes:
        for t in ("", "wrong", TOKEN + "x", TOKEN[:-1]):
            assert api(r.method, r.path, r.example, token=t)[0] == 401
    assert api("GET", "/health", token="")[1]["ok"] is True


def test_it_describes_itself(api):
    spec = api("GET", "/openapi.json", token="")[1]
    assert spec["info"]["version"] == pricehawk.__version__
    assert {r.path for r in api.routes} <= set(spec["paths"])


def test_bad_requests_get_a_plain_answer(api):
    post = next(r.path for r in api.routes if r.method == "POST")
    assert api("POST", post, raw="{not json")[0] == 400
    assert api("POST", post, body=[1])[0] == 400
    assert api("POST", post, body={})[0] == 400
    assert api("POST", post, raw="a=1", headers={"Content-Type": "text/plain"})[0] == 415
    assert api("POST", post, raw="{}", headers={"Content-Length": str(apihost.MAX_BODY + 1)})[0] == 413
    assert api("GET", "/v1/nope")[0] == 404
    assert api("GET", post)[0] == 405


def test_the_network_needs_a_choice_and_a_real_secret(monkeypatch, capsys):
    import argparse
    p = argparse.ArgumentParser()
    apihost.add_arguments(p, 0)
    monkeypatch.delenv(apihost.TOKEN_ENV, raising=False)
    assert apihost.serve("x", "1", [], p.parse_args(["--host", "0.0.0.0"])) == 4
    assert apihost.serve("x", "1", [], p.parse_args(["--host", "0.0.0.0", "--allow-network"])) == 4
    monkeypatch.setenv(apihost.TOKEN_ENV, "short")
    assert apihost.serve("x", "1", [], p.parse_args([])) == 4

def test_prices_are_rupees_in_and_out(api):
    row = {"sku": "A", "price": 499.5, "compare_at": 999}
    assert api("POST", "/v1/prices", {"prices": [row]})[1] == {"recorded": 1}
    d = api("GET", "/v1/check")[1]
    assert d["listings"][0]["price"] == 499.5 and d["listings"][0]["compare_at"] == 999
    p = api("POST", "/v1/precheck", {"starts": "2099-01-01", "prices": [{"sku": "A", "price": 400, "compare_at": 999}]})[1]
    assert p["listings"][0]["price"] == 400 and sum(p["counts"].values()) == 1
    assert api("GET", "/v1/verify")[1]["ok"] is True
    assert api("POST", "/v1/prices", {"prices": [{"sku": "A"}]})[0] == 400
    assert api("GET", "/v1/prior?sku=A&on=soon")[0] == 400


def test_many_writers_keep_the_log_whole(api):
    ts = [threading.Thread(target=api, args=("POST", "/v1/prices", {"prices": [{"sku": str(i), "price": 10}]})) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    v = api("GET", "/v1/verify")[1]
    assert v["ok"] and v["lines"] == 6


def _finish(api, job, headers=None, token=None):
    import time
    for _ in range(200):
        s, d = api("GET", "/v1/jobs/" + job, **({"token": token} if token else {}))
        if s != 200 or d["state"] in ("done", "failed"):
            return s, d
        time.sleep(.05)
    raise AssertionError("the job never finished")


def test_long_work_can_run_in_the_background(api):
    r = next(r for r in api.routes if r.method == "POST" and r.path not in SKIP)
    s, d = api("POST", r.path, r.example, headers={"Prefer": "respond-async"})
    assert s == 202 and d["look_at"] == "/v1/jobs/" + d["job"]
    s, d = _finish(api, d["job"])
    assert d["state"] == "done" and "error" not in d["result"]
    s, d = api("POST", r.path, {}, headers={"Prefer": "respond-async"})
    assert _finish(api, d["job"])[1]["state"] == "failed"
    assert api("GET", "/v1/jobs/nope")[0] == 404


def test_each_app_gets_its_own_key(tmp_path, capsys):
    import argparse
    ran = []
    routes = [apihost.Route("GET", "/v1/a", "a", lambda b, q: {"a": 1}), apihost.Route("POST", "/v1/b", "b", lambda b, q: ran.append(b) or {"b": 1}, {"x": 1})]
    p, f, log = argparse.ArgumentParser(), str(tmp_path / "keys.json"), str(tmp_path / "log.jsonl")
    apihost.add_arguments(p, 0)

    def new(*args):
        code = apihost.serve("x", "1", routes, p.parse_args(["--keys", f, *args]))
        return code, capsys.readouterr().out.strip().splitlines()[-1:]
    reader, writer = new("--new-key", "reader", "--calls", "GET *", "--per-minute", "3")[1][0], new("--new-key", "writer", "--days", "1")[1][0]
    assert new("--new-key", "reader")[0] == 4 and new("--new-key", "z", "--calls", "GET /v1/zzz")[0] == 4
    text = open(f, encoding="utf-8").read()
    assert reader not in text and writer not in text          # only fingerprints are kept
    httpd = apihost.make_server("x", "1", routes, apihost.Keys(path=f), log=log)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method, path, token, body=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=30)
        c.request(method, path, json.dumps(body) if body else None, {"Authorization": "Bearer " + token, "Content-Type": "application/json", **h})
        r = c.getresponse()
        out = r.status, json.loads(r.read())
        c.close()
        return out
    assert call("GET", "/v1/a", reader)[0] == 200 and call("POST", "/v1/b", reader, {"x": 1})[0] == 403 and not ran
    assert call("POST", "/v1/b", writer, {"secret": "s3cret"})[0] == 200
    job = call("POST", "/v1/b", writer, {"x": 1}, Prefer="respond-async")[1]["job"]
    assert call("GET", "/v1/jobs/" + job, reader)[0] == 404   # another app can't see it
    assert call("GET", "/v1/a", reader)[0] == 429             # its fourth call this minute
    keys = json.load(open(f, encoding="utf-8"))["keys"]
    keys[1]["expires"] = "2020-01-01"
    apihost.write_keys(f, keys)
    assert call("GET", "/v1/a", writer)[0] == 401             # ended
    assert new("--remove-key", "reader")[0] == 0
    assert call("GET", "/v1/a", reader)[0] == 401             # removed, with no restart
    seen = [json.loads(x) for x in open(log, encoding="utf-8")]
    assert {"reader", "writer"} == {x["key"] for x in seen} and "s3cret" not in json.dumps(seen)
    httpd.shutdown()
    httpd.server_close()
