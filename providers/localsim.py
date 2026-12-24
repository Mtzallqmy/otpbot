"""Own-SIM pool adapter.

The numbers here are real SIMs the operator owns. An Android phone (or a
GSM modem / SIM box) forwards every incoming SMS to the bundled gateway
HTTP endpoint, which writes it into the `inbox` table. This adapter turns
those numbers into a free, unlimited "provider".
"""
from .base import Provider, Offer, Order


class LocalSim(Provider):
    def __init__(self, store):
        self.store = store
        self.name = "own-sim"
        self.label = "own-sim"

    def available(self):
        return True

    def balance(self):
        return 0.0  # free: operator-owned SIMs

    def offers(self, service):
        rows = self.store.sims_for_service(service)
        return [Offer(self.name, service, r["number"], 0.0, 1) for r in rows]

    def display_country(self, key):
        return str(key)

    def buy(self, service, country):
        number = str(country)
        if not number.startswith("+"):
            number = "+" + number
        row = self.store.get_sim(number)
        if not row:
            raise RuntimeError("number not registered in own-sim pool")
        if service not in (row["services"] or "").lower().split(","):
            raise RuntimeError(f"number not enabled for {service}")
        # order_id == the phone number; the row's `created` timestamp is the
        # watermark used when scanning the inbox.
        return Order(self.name, number, number, service, number, 0.0)

    def check(self, order):
        code, text = self.store.latest_code(order["phone"], order["created"])
        if code:
            return "received", code
        return "waiting", None

    def cancel(self, order):
        # nothing to release; number stays in the pool
        return True
