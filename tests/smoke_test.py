#!/usr/bin/env python3
"""Offline smoke test: storage, own-SIM flow, gateway webhook, code extraction."""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

DB = os.path.join(tempfile.mkdtemp(), "test.sqlite3")
os.environ["DB_PATH"] = DB
os.environ["GATEWAY_TOKEN"] = "t0ken"
os.environ["GATEWAY_PORT"] = "18080"

import config as C  # noqa: E402
import gateway  # noqa: E402
from storage import Store, extract_code  # noqa: E402
from providers.localsim import LocalSim  # noqa: E402
from providers.freepool import (  # noqa: E402
    NUMBER_LINK_RE, TEXT_BLOCK_RE, FreePool,
    parse_receive_sms_io, parse_temp_sms, parse_free_sms_receive,
)


def post(payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18080/sms",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-Gateway-Token": "t0ken"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def main():
    store = Store(DB)

    # 1. code extraction on realistic bodies
    cases = {
        "Telegram code: 51337. Do not give this code to anyone.": "51337",
        "Your WhatsApp code: 482-916\n\nTap to copy": "482916",
        "VK: 9921 is your code": "9921",
        "G-123456 is your Google verification code.": "123456",
        "no code here": None,
    }
    for body, want in cases.items():
        got = extract_code(body)
        assert got == want, (body, got, want)

    # 2. own-sim buy → waiting → gateway POST → received
    store.add_sim("+989120000001", "telegram,whatsapp")
    sim = LocalSim(store)
    order = sim.buy("telegram", "+989120000001")
    lid = store.add_order(7, "own-sim", order.order_id, order.phone,
                          "telegram", order.country, 0, 900)
    row = store.get_order(lid)
    assert sim.check(row)[0] == "waiting"

    httpd = ThreadingHTTPServer(("127.0.0.1", 18080), gateway.make_handler(store))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    time.sleep(0.2)

    # bad token rejected
    req = urllib.request.Request(
        "http://127.0.0.1:18080/sms",
        data=json.dumps({"number": "+989120000001", "text": "x"}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=5)
        raise AssertionError("bad token should have failed")
    except urllib.error.HTTPError as exc:
        assert exc.code == 401

    res = post({"number": "+989120000001", "text": "Telegram code: 777123", "sender": "Telegram"})
    assert res["ok"], res

    state, code = sim.check(store.get_order(lid))
    assert state == "received" and code == "777123", (state, code)

    # form-encoded variant
    body = b"number=%2B989120000001&text=WhatsApp+code%3A+555111"
    req = urllib.request.Request("http://127.0.0.1:18080/sms", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "X-Gateway-Token": "t0ken"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        assert json.load(r)["ok"]

    # 3. HTML regexes used by the public pool
    html = '<a href="/sms/12345678901/">+1 234 567 8901</a><a href="/sms/98765432109/">x</a>'
    assert NUMBER_LINK_RE.findall(html) == ["12345678901", "98765432109"]
    assert TEXT_BLOCK_RE.findall('<div class="msg">Telegram code: 445566</div>')

    # 4. free public pool: fixtures from the three sites
    fx = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
    io_msgs = parse_receive_sms_io(open(os.path.join(fx, "io_number.html"), encoding="utf-8").read())
    ts_msgs = parse_temp_sms(open(os.path.join(fx, "tempsms.html"), encoding="utf-8").read())
    fsr_msgs = parse_free_sms_receive(open(os.path.join(fx, "fsr.html"), encoding="utf-8").read())
    assert len(io_msgs) >= 3 and io_msgs[0]["ts"] == 1798124698, io_msgs[:1]
    assert "verification code 383061" in " ".join(m["text"] for m in io_msgs)
    assert len(ts_msgs) >= 3 and "Google verification code" in ts_msgs[0]["text"]
    assert len(fsr_msgs) >= 3 and "Amazon OTP" in fsr_msgs[0]["text"]

    # 5. FreePool flow with a local stub source (no network)
    class StubSource:
        key = "stub"
        label = "stub"
        def __init__(self):
            self.msgs = [{"sig": "old", "ts": 100, "sender": "X", "text": "old 1111"}]
        def numbers(self, service):
            return [("1234567890", None)]
        def messages(self, digits, hint=None):
            return list(self.msgs)

    pool = FreePool(sources=["io"])            # keeps class registry intact
    stub = StubSource()
    pool.sources = {"stub": stub}
    pool.order_keys = ["stub"]
    pool.offers("telegram")
    o = pool.buy("telegram", "stub:1234567890")
    assert o.phone == "+1234567890", o.phone
    row = {"order_id": o.order_id}
    assert pool.check(row) == ("waiting", None)
    stub.msgs.insert(0, {"sig": "new", "ts": 200, "sender": "Telegram",
                         "text": "Telegram code: 918273"})
    assert pool.check(row) == ("received", "918273"), pool.check(row)

    # 6. Twilio-style webhook payload lands in the own-sim inbox
    res = post({"To": "+989120000001", "From": "+15550001111",
                "Body": "Your code is 246810"})
    assert res["ok"], res
    code, text = store.latest_code("+989120000001", 0)
    assert code == "246810", (code, text)

    httpd.shutdown()

    print("SMOKE_OK")


if __name__ == "__main__":
    main()
