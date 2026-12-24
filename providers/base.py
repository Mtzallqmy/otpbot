"""Provider interface + tiny stdlib HTTP helper."""
import json
import urllib.parse
import urllib.request
import gzip

from codes import extract_code  # noqa: E402


def request(url, method="GET", data=None, headers=None, timeout=25, form=False):
    hdrs = {"User-Agent": "otpbot/1.0", "Accept": "application/json, text/plain, */*"}
    hdrs.update(headers or {})
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = json.dumps(data).encode()
            hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
    txt = raw.decode("utf-8", "replace")
    try:
        return json.loads(txt)
    except Exception:
        return txt


class Offer:
    __slots__ = ("provider", "service", "country", "price", "count")

    def __init__(self, provider, service, country, price=0.0, count=0):
        self.provider = provider
        self.service = service
        self.country = str(country)
        self.price = float(price or 0)
        self.count = int(count or 0)

    def __repr__(self):
        return f"<Offer {self.provider} {self.service} {self.country} {self.price} x{self.count}>"


class Order:
    __slots__ = ("provider", "order_id", "phone", "service", "country", "cost")

    def __init__(self, provider, order_id, phone, service, country, cost=0.0):
        self.provider = provider
        self.order_id = str(order_id)
        self.phone = phone
        self.service = service
        self.country = str(country)
        self.cost = float(cost or 0)


class Provider:
    name = "base"
    label = "base"

    def available(self):
        return False

    def balance(self):
        return 0.0

    def offers(self, service):
        return []

    def countries(self):
        """Return {country_key: display_name} when the provider exposes one."""
        return {}

    def buy(self, service, country):
        raise NotImplementedError

    def check(self, order):
        """order: sqlite Row. Return (state, code). state: waiting|received|canceled|expired"""
        raise NotImplementedError

    def cancel(self, order):
        return False
