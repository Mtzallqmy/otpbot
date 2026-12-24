#!/usr/bin/env python3
"""OTP number bot — one Telegram bot, several number sources.

Run:  BOT_TOKEN=123:abc python3 bot.py
"""
import re
import sys
import threading
import time
import traceback

import config as C
from providers import build
from storage import Store, bind_admins, extract_code, now
from tg import TG, TelegramError

SERVICES = ("telegram", "whatsapp")
SERVICE_ALIASES = {
    "tg": "telegram", "telegram": "telegram",
    "wa": "whatsapp", "whatsapp": "whatsapp", "whats": "whatsapp",
}

HELP = (
    "<b>Commands</b>\n"
    "/services — supported services\n"
    "/countries &lt;service&gt; — cheapest live numbers, all providers\n"
    "/buy &lt;service&gt; &lt;provider&gt; &lt;country&gt; — reserve a number\n"
    "/orders — your active + recent orders\n"
    "/code &lt;order#&gt; — force a refresh\n"
    "/cancel &lt;order#&gt; — release the number\n"
    "/balance — provider balances\n"
    "/free &lt;service&gt; — free numbers, all free sources\n"
    "/grab &lt;service&gt; — auto-pick the freshest free number\n"
    "/freefile &lt;service&gt; — free numbers as a .txt file\n"
    "/pool — free public numbers (short list)\n"
    "/sims — your own SIM pool\n"
    "/addsim &lt;number&gt; [services] — register a SIM you own\n"
    "/delsim &lt;number&gt; — remove a SIM\n"
    "/help — this list"
)

ADMIN_HELP = (
    "\n\n<b>Admin</b>\n"
    "/grant &lt;chat_id&gt; — allow a chat (OPEN_ACCESS=0 mode)\n"
    "/revoke &lt;chat_id&gt;\n"
    "/users — allow-list"
)


class Bot:
    def __init__(self, token, store, providers):
        self.tg = TG(token)
        self.store = store
        self.prov = providers
        self._rot = {}      # local order id -> number of free auto-repicks

    # ------------------------------------------------------------------ utils
    def send(self, chat_id, text):
        try:
            self.tg.send(chat_id, text)
        except Exception:
            traceback.print_exc()

    def is_admin(self, chat_id):
        return chat_id in C.ADMIN_IDS

    def can_use(self, chat_id):
        return self.is_admin(chat_id) or C.OPEN_ACCESS or self.store.allowed(chat_id, False)

    def provider_order(self):
        # paid/registered first, own-sim next, public pool last
        pref = ["sms-activate", "grizzly", "5sim", "own-sim", "public-pool"]
        return [n for n in pref if n in self.prov]

    # --------------------------------------------------------------- rendering
    def fmt_offers(self, service, limit=25):
        rows = []
        for name in self.provider_order():
            p = self.prov[name]
            try:
                offers = p.offers(service)
            except Exception:
                offers = []
            for o in offers:
                if o.count is None or o.count <= 0:
                    continue
                rows.append((o.price, name, o.country, o.count, p))
        if not rows:
            return "No live offers for <b>%s</b> right now." % service
        rows.sort(key=lambda r: (r[0], -r[3]))
        lines = ["<b>%s</b> — %d offers (cheapest first)" % (service, len(rows))]
        for price, name, country, count, p in rows[:limit]:
            try:
                disp = p.display_country(country) if hasattr(p, "display_country") else country
            except Exception:
                disp = country
            lines.append("• <code>%s | %s | %s</code> — $%.2f · %d left"
                         % (name, disp[:28], country, price, count))
        lines.append("\nBuy: <code>/buy %s &lt;provider&gt; &lt;country&gt;</code>" % service)
        lines.append("Use the value after the middle bar as &lt;country&gt;.")
        return "\n".join(lines)

    def fmt_orders(self, chat_id):
        rows = self.store.recent_orders(chat_id, 12)
        if not rows:
            return "No orders yet."
        out = ["<b>Recent orders</b>"]
        for r in rows:
            state = r["state"]
            code = (" — code <b>%s</b>" % r["code"]) if r["code"] else ""
            out.append("#%d %s %s <code>%s</code> [%s]%s"
                       % (r["id"], r["service"], r["provider"], r["phone"], state, code))
        out.append("\n<code>/code &lt;order#&gt;</code> to refresh now.")
        return "\n".join(out)

    # ------------------------------------------------------------- commands
    def cmd_start(self, chat_id, args):
        self.send(chat_id,
                  "Activation-number bot online.\n\n" + HELP + "\n\n"
                  "Pick a source:\n"
                  "• <b>sms-activate / grizzly / 5sim</b> — paid API pools, any country\n"
                  "• <b>own-sim</b> — SIMs you own, forwarded by your phone gateway (free)\n"
                  "• <b>public-pool</b> — shared free inboxes (free, unreliable)")

    def cmd_services(self, chat_id, args):
        self.send(chat_id, "Supported services: " + ", ".join(SERVICES))

    def cmd_countries(self, chat_id, args):
        if not args:
            return self.send(chat_id, "Usage: /countries <telegram|whatsapp>")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "Unknown service. Use: " + ", ".join(SERVICES))
        self.tg.typing(chat_id)
        self.send(chat_id, self.fmt_offers(svc))

    def cmd_buy(self, chat_id, args):
        if len(args) < 3:
            return self.send(chat_id, "Usage: /buy <service> <provider> <country>\n"
                                      "Example: /buy telegram 5sim russia")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "Unknown service. Use: " + ", ".join(SERVICES))
        self._do_buy(chat_id, svc, args[1].lower(), args[2])

    def _do_buy(self, chat_id, svc, pname, country, note=""):
        p = self.prov.get(pname)
        if not p:
            return self.send(chat_id, "Unknown provider. Have: " + ", ".join(self.provider_order()))
        if not p.available():
            return self.send(chat_id, "Provider %s is not configured." % pname)
        try:
            order = p.buy(svc, country)
        except Exception as exc:
            return self.send(chat_id, "Purchase failed: %s" % str(exc)[:200])
        lid = self.store.add_order(chat_id, pname, order.order_id, order.phone,
                                   svc, str(country), order.cost, C.ORDER_TTL)
        extra = (note + "\n") if note else ""
        self.send(chat_id,
                  "%sOrder <b>#%d</b> live.\n"
                  "Number: <code>%s</code>\n"
                  "Service: %s · source: %s · cost $%.2f\n\n"
                  "Enter this number in the app, then wait — the code is pushed here "
                  "automatically. /cancel %d to release it."
                  % (extra, lid, order.phone, svc, pname, order.cost, lid))

    def cmd_free(self, chat_id, args):
        if not args:
            return self.send(chat_id, "Usage: /free <telegram|whatsapp>")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "Unknown service. Use: " + ", ".join(SERVICES))
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "Free pool is disabled (FREEPOOL_ENABLED=0).")
        self.tg.typing(chat_id)
        offers = p.offers(svc)
        if not offers:
            return self.send(chat_id, "Free sources returned no numbers right now.")
        lines = ["<b>Free numbers — %s</b> (%d found)" % (svc, len(offers))]
        for o in offers[:30]:
            lines.append("• <code>%s</code>" % o.country)
        lines.append("\nAuto-pick the freshest: <code>/grab %s</code>" % svc)
        lines.append("Reserve a specific one: <code>/buy %s public-pool &lt;key&gt;</code>" % svc)
        self.send(chat_id, "\n".join(lines))

    def cmd_grab(self, chat_id, args):
        if not args:
            return self.send(chat_id, "Usage: /grab <telegram|whatsapp>")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "Unknown service. Use: " + ", ".join(SERVICES))
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "Free pool is disabled (FREEPOOL_ENABLED=0).")
        self.tg.typing(chat_id)
        try:
            key = p.fresh_key(svc)
        except Exception as exc:
            return self.send(chat_id, "Free pool error: %s" % str(exc)[:160])
        if not key:
            return self.send(chat_id, "No free numbers available right now.")
        self._do_buy(chat_id, svc, "public-pool", key, note="Auto-picked from free pool.")

    def cmd_freefile(self, chat_id, args):
        if not args:
            return self.send(chat_id, "Usage: /freefile <telegram|whatsapp>")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "Unknown service. Use: " + ", ".join(SERVICES))
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "Free pool is disabled (FREEPOOL_ENABLED=0).")
        self.tg.typing(chat_id)
        offers = p.offers(svc)
        if not offers:
            return self.send(chat_id, "Free sources returned no numbers right now.")
        rows = ["source,key,number,buy_command"]
        for o in offers:
            src = o.country.split(":", 1)[0]
            rows.append("%s,%s,%s,/buy %s public-pool %s" % (src, o.country, o.country.split(":")[-1], svc, o.country))
        fname = "free-numbers-%s.txt" % svc
        try:
            self.tg.send_document(chat_id, fname, "\n".join(rows) + "\n",
                                  caption="%d free numbers for %s" % (len(offers), svc))
        except Exception as exc:
            return self.send(chat_id, "Could not send file: %s" % str(exc)[:160])

    def cmd_orders(self, chat_id, args):
        self.send(chat_id, self.fmt_orders(chat_id))

    def cmd_code(self, chat_id, args):
        if len(args) != 1 or not args[0].isdigit():
            return self.send(chat_id, "Usage: /code <order#>")
        lid = int(args[0])
        row = self.store.get_order(lid)
        if not row or (row["chat_id"] != chat_id and not self.is_admin(chat_id)):
            return self.send(chat_id, "No such order.")
        p = self.prov.get(row["provider"])
        try:
            state, code = p.check(row) if p else ("waiting", None)
        except Exception as exc:
            state, code = "waiting", None
            return self.send(chat_id, "Check error: %s" % str(exc)[:160])
        if code:
            self.store.set_order(lid, state="received", code=code)
            return self.send(chat_id, "Code for #%d: <b>%s</b>" % (lid, code))
        self.send(chat_id, "Still waiting. State: %s" % state)

    def cmd_cancel(self, chat_id, args):
        if len(args) != 1 or not args[0].isdigit():
            return self.send(chat_id, "Usage: /cancel <order#>")
        lid = int(args[0])
        row = self.store.get_order(lid)
        if not row or (row["chat_id"] != chat_id and not self.is_admin(chat_id)):
            return self.send(chat_id, "No such order.")
        if row["state"] != "waiting":
            return self.send(chat_id, "Order #%d is already %s." % (lid, row["state"]))
        p = self.prov.get(row["provider"])
        ok = False
        try:
            ok = bool(p and p.cancel(row))
        except Exception:
            ok = False
        self.store.set_order(lid, state="canceled")
        self.send(chat_id, "Order #%d released." % lid if ok else
                  "Order #%d marked canceled (provider did not confirm)." % lid)

    def cmd_balance(self, chat_id, args):
        lines = ["<b>Balances</b>"]
        for name in self.provider_order():
            p = self.prov[name]
            try:
                bal = p.balance()
            except Exception:
                bal = 0.0
            lines.append("• %s — $%.2f%s" % (name, bal, "" if p.available() else " (off)"))
        self.send(chat_id, "\n".join(lines))

    def cmd_pool(self, chat_id, args):
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "Public pool is disabled (FREEPOOL_ENABLED=0).")
        nums = p.offers("telegram")
        if not nums:
            return self.send(chat_id, "Pool returned no numbers right now (site layout changed?).")
        lines = ["<b>Free public numbers</b> — shared inboxes, codes may be burnt"]
        for o in nums[:25]:
            lines.append("• <code>%s</code>" % o.country)
        lines.append("\nReserve with: <code>/buy telegram public-pool &lt;number&gt;</code>")
        self.send(chat_id, "\n".join(lines))

    def cmd_sims(self, chat_id, args):
        rows = self.store.list_sims()
        if not rows:
            return self.send(chat_id, "No SIMs registered. /addsim +98912xxxxxxx telegram,whatsapp")
        lines = ["<b>Own-SIM pool</b>"]
        for r in rows:
            lines.append("• <code>%s</code> — %s" % (r["number"], r["services"]))
        lines.append("\nReserve with: <code>/buy telegram own-sim &lt;number&gt;</code>")
        self.send(chat_id, "\n".join(lines))

    def cmd_addsim(self, chat_id, args):
        if not args:
            return self.send(chat_id, "Usage: /addsim <number> [telegram,whatsapp]")
        num = args[0].strip()
        if not num.startswith("+"):
            num = "+" + num.lstrip("0") if not num.startswith("00") else "+" + num[2:]
        services = args[1].lower() if len(args) > 1 else "telegram,whatsapp"
        self.store.add_sim(num, services, chat_id)
        self.send(chat_id, "Added <code>%s</code> for %s." % (num, services))

    def cmd_delsim(self, chat_id, args):
        if not args:
            return self.send(chat_id, "Usage: /delsim <number>")
        ok = self.store.del_sim(args[0] if args[0].startswith("+") else "+" + args[0])
        self.send(chat_id, "Removed." if ok else "Not in the pool.")

    def cmd_grant(self, chat_id, args):
        if not self.is_admin(chat_id):
            return
        if not args or not args[0].lstrip("-").isdigit():
            return self.send(chat_id, "Usage: /grant <chat_id>")
        self.store.grant(int(args[0]))
        self.send(chat_id, "Granted %s." % args[0])

    def cmd_revoke(self, chat_id, args):
        if not self.is_admin(chat_id):
            return
        if not args or not args[0].lstrip("-").isdigit():
            return self.send(chat_id, "Usage: /revoke <chat_id>")
        self.store.revoke(int(args[0]))
        self.send(chat_id, "Revoked %s." % args[0])

    def cmd_users(self, chat_id, args):
        if not self.is_admin(chat_id):
            return
        rows = self.store.allow_list()
        if not rows:
            return self.send(chat_id, "Allow-list is empty."
                             + (" OPEN_ACCESS=1 so everyone can use the bot." if C.OPEN_ACCESS else ""))
        self.send(chat_id, "\n".join("• %s — %s" % (r["chat_id"], r["role"]) for r in rows))

    # -------------------------------------------------------------- dispatch
    HANDLERS = {
        "start": cmd_start, "help": cmd_start,
        "services": cmd_services,
        "countries": cmd_countries,
        "buy": cmd_buy,
        "free": cmd_free,
        "freefile": cmd_freefile,
        "grab": cmd_grab,
        "orders": cmd_orders,
        "code": cmd_code,
        "cancel": cmd_cancel,
        "balance": cmd_balance,
        "pool": cmd_pool,
        "sims": cmd_sims,
        "addsim": cmd_addsim,
        "delsim": cmd_delsim,
        "grant": cmd_grant,
        "revoke": cmd_revoke,
        "users": cmd_users,
    }

    def handle_message(self, msg):
        chat_id = msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        if not text:
            return
        if not self.can_use(chat_id):
            return self.send(chat_id, "This bot is private. Ask the owner to /grant your chat id: %s"
                             % chat_id)
        if not text.startswith("/"):
            return self.send(chat_id, "Use /help to see commands.")
        parts = text.split()
        cmd = parts[0][1:].split("@")[0].lower()
        args = parts[1:]
        fn = self.HANDLERS.get(cmd)
        if not fn:
            return self.send(chat_id, "Unknown command. /help")
        try:
            fn(self, chat_id, args)
        except Exception as exc:
            traceback.print_exc()
            self.send(chat_id, "Error: %s" % str(exc)[:200])

    # ------------------------------------------------------------------ loops
    def poll_orders(self):
        while True:
            try:
                self.store.expire_old()
                for row in self.store.waiting_orders():
                    p = self.prov.get(row["provider"])
                    if not p:
                        continue
                    # free pool: no code yet → auto-repick a fresher number (max 4 swaps)
                    if (row["provider"] == "public-pool"
                            and now() - int(row["created"] or 0) >= 75
                            and self._rot.get(row["id"], 0) < 4
                            and hasattr(p, "fresh_key")):
                        self._rot[row["id"]] = self._rot.get(row["id"], 0) + 1
                        try:
                            nk = p.fresh_key(row["service"])
                            if nk and nk != row["country"]:
                                o = p.buy(row["service"], nk)
                                self.store.rotate_order(row["id"], o.order_id, o.phone, nk, C.ORDER_TTL)
                                self.send(row["chat_id"],
                                          "No code on <code>%s</code> yet — switched to a fresh number: <code>%s</code>"
                                          % (row["phone"], o.phone))
                                continue
                        except Exception:
                            pass
                    try:
                        state, code = p.check(row)
                    except Exception:
                        continue
                    if state == "received" and code:
                        self.store.set_order(row["id"], state="received", code=code)
                        self.send(row["chat_id"],
                                  "Code received for <code>%s</code>\n<b>%s</b>"
                                  % (row["phone"], code))
                    elif state in ("canceled", "expired"):
                        self.store.set_order(row["id"], state=state)
                        self.send(row["chat_id"],
                                  "Order #%d (%s) ended without a code: %s"
                                  % (row["id"], row["phone"], state))
            except Exception:
                traceback.print_exc()
            time.sleep(C.POLL_INTERVAL)

    def run(self):
        threading.Thread(target=self.poll_orders, daemon=True).start()
        print("bot running", flush=True)
        while True:
            try:
                for upd in self.tg.get_updates(C.TG_LONGPOLL):
                    msg = upd.get("message")
                    if msg:
                        self.handle_message(msg)
            except TelegramError as exc:
                print("telegram error:", exc, flush=True)
                time.sleep(3)
            except Exception:
                traceback.print_exc()
                time.sleep(3)


def main():
    if not C.BOT_TOKEN:
        print("BOT_TOKEN is required", file=sys.stderr)
        sys.exit(1)
    bind_admins(C.ADMIN_IDS)
    store = Store(C.DB_PATH)
    providers = build(store)

    if C.GATEWAY_ENABLED:
        import gateway
        threading.Thread(target=gateway.serve, args=(store,), daemon=True).start()
        print("gateway on %s:%d" % (C.GATEWAY_HOST, C.GATEWAY_PORT), flush=True)

    Bot(C.BOT_TOKEN, store, providers).run()


if __name__ == "__main__":
    main()
