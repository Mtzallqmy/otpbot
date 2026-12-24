"""5sim.net v1 adapter (Bearer auth, JSON)."""
from .base import Provider, Offer, Order, request, extract_code

PRODUCTS = {"telegram": "telegram", "whatsapp": "whatsapp"}


class FiveSim(Provider):
    def __init__(self, key, base="https://5sim.net/v1"):
        self.key = (key or "").strip()
        self.base = base.rstrip("/")
        self.name = "5sim"
        self.label = "5sim"
        self._countries = {}

    def available(self):
        return bool(self.key)

    def _get(self, path):
        return request(self.base + path, headers={
            "Authorization": f"Bearer {self.key}",
            "Accept": "application/json",
        })

    def balance(self):
        try:
            d = self._get("/user/profile")
        except Exception:
            return 0.0
        return float(d.get("balance", 0)) if isinstance(d, dict) else 0.0

    def countries(self):
        if self._countries:
            return self._countries
        try:
            d = self._get("/guest/countries")
        except Exception:
            return {}
        out = {}
        if isinstance(d, dict):
            for key, node in d.items():
                if isinstance(node, dict):
                    out[str(key)] = node.get("text_en") or node.get("name") or str(key)
        self._countries = out
        return out

    def offers(self, service):
        product = PRODUCTS.get(service, service)
        out = []
        try:
            d = self._get(f"/guest/prices?product={product}")
        except Exception:
            return out
        if not isinstance(d, dict):
            return out
        # response: {product: {country: {operator: {cost, count}}}}
        for pnode in d.values():
            if not isinstance(pnode, dict):
                continue
            for country, ops in pnode.items():
                if not isinstance(ops, dict):
                    continue
                best_price, best_cnt = None, 0
                for op, item in ops.items():
                    if not isinstance(item, dict):
                        continue
                    price = float(item.get("cost", 0) or 0)
                    cnt = int(item.get("count", 0) or 0)
                    if cnt <= 0:
                        continue
                    if best_price is None or price < best_price:
                        best_price, best_cnt = price, cnt
                if best_price is not None:
                    out.append(Offer(self.name, service, str(country), best_price, best_cnt))
        return out

    def display_country(self, key):
        return self.countries().get(str(key), str(key))

    def buy(self, service, country):
        product = PRODUCTS.get(service, service)
        try:
            d = self._get(f"/user/buy/activation/{country}/any/{product}")
        except Exception as exc:
            raise RuntimeError(f"5sim buy failed: {exc}")
        if isinstance(d, dict) and d.get("id"):
            return Order(self.name, d["id"], d.get("phone", ""), service, str(country),
                         d.get("price", 0))
        raise RuntimeError(f"5sim buy rejected: {str(d)[:120]}")

    def check(self, order):
        try:
            d = self._get(f"/user/check/{order['order_id']}")
        except Exception:
            return "waiting", None
        if not isinstance(d, dict):
            return "waiting", None
        sms = d.get("sms") or []
        if sms:
            last = sms[-1]
            code = last.get("code") or extract_code(last.get("text", ""))
            if code:
                return "received", str(code)
        status = (d.get("status") or "").upper()
        if status in ("CANCELED", "CANCEL"):
            return "canceled", None
        if status in ("TIMEOUT", "TIMEDOUT"):
            return "expired", None
        return "waiting", None

    def cancel(self, order):
        try:
            self._get(f"/user/cancel/{order['order_id']}")
            return True
        except Exception:
            return False
