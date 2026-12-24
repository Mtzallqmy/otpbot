"""sms-activate.org API v1 adapter (also works for grizzlysms / sms-man clones
that expose the same handler_api.php endpoint)."""
import urllib.parse

from .base import Provider, Offer, Order, request

SERVICE_CODES = {"telegram": "tg", "whatsapp": "wa"}


class SmsActivate(Provider):
    def __init__(self, key, base="https://api.sms-activate.org/stubs/handler_api.php",
                 label="sms-activate"):
        self.key = (key or "").strip()
        self.base = base
        self.name = label
        self.label = label
        self._countries = {}

    def available(self):
        return bool(self.key)

    def _call(self, **params):
        params["api_key"] = self.key
        url = self.base + "?" + urllib.parse.urlencode(params)
        return request(url)

    # ---- account ----
    def balance(self):
        try:
            r = self._call(action="getBalance")
        except Exception:
            return 0.0
        s = str(r)
        if "ACCESS_BALANCE:" in s:
            try:
                return float(s.split("ACCESS_BALANCE:")[1].strip())
            except Exception:
                return 0.0
        return 0.0

    # ---- catalogue ----
    def countries(self):
        if self._countries:
            return self._countries
        try:
            r = self._call(action="getCountries")
        except Exception:
            return {}
        out = {}
        if isinstance(r, dict):
            for code, node in r.items():
                if isinstance(node, dict):
                    out[str(code)] = node.get("eng") or node.get("rus") or str(code)
        self._countries = out
        return out

    def offers(self, service):
        sc = SERVICE_CODES.get(service, service)
        out = []
        try:
            prices = self._call(action="getPrices", service=sc, country="0")
        except Exception:
            return out
        if not isinstance(prices, dict):
            return out
        names = self.countries()
        for code, node in prices.items():
            if not isinstance(node, dict):
                continue
            item = node.get(sc) or node.get(sc.upper())
            if not isinstance(item, dict):
                continue
            out.append(Offer(
                self.name, service, str(code),
                item.get("cost", 0), item.get("count", 0),
            ))
        return out

    def display_country(self, key):
        return self.countries().get(str(key), str(key))

    # ---- order lifecycle ----
    def buy(self, service, country):
        sc = SERVICE_CODES.get(service, service)
        # v2 first (returns JSON), fallback to legacy ACCESS_NUMBER format
        try:
            r = self._call(action="getNumberV2", service=sc, country=str(country))
        except Exception:
            r = None
        if isinstance(r, dict) and r.get("activationId"):
            return Order(self.name, r["activationId"], r.get("phoneNumber", ""),
                         service, str(country), r.get("activationCost", 0))
        r = self._call(action="getNumber", service=sc, country=str(country))
        s = str(r)
        if s.startswith("ACCESS_NUMBER:"):
            _, oid, phone = s.split(":", 2)
            return Order(self.name, oid, phone, service, str(country), 0)
        raise RuntimeError(f"{self.name} buy rejected: {s[:120]}")

    def check(self, order):
        try:
            r = self._call(action="getStatus", id=str(order["order_id"]))
        except Exception:
            return "waiting", None
        s = str(r)
        if s.startswith("STATUS_OK:"):
            return "received", s.split(":", 1)[1].strip()
        if "STATUS_CANCEL" in s:
            return "canceled", None
        return "waiting", None

    def cancel(self, order):
        try:
            s = str(self._call(action="setStatus", id=str(order["order_id"]), status="8"))
        except Exception:
            return False
        return "ACCESS_CANCEL" in s or "EARLY_CANCEL" in s
