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
    "<b>الأوامر</b>\n"
    "/services — الخدمات المدعومة\n"
    "/countries &lt;الخدمة&gt; — أرخص الأرقام المتاحة من كل المصادر\n"
    "/buy &lt;الخدمة&gt; &lt;المصدر&gt; &lt;الدولة&gt; — حجز رقم\n"
    "/orders — طلباتك الحالية والأخيرة\n"
    "/code &lt;رقم الطلب&gt; — تحديث فوري\n"
    "/cancel &lt;رقم الطلب&gt; — تحرير الرقم\n"
    "/balance — أرصدة المصادر\n"
    "/free &lt;الخدمة&gt; — أرقام مجانية من كل المصادر المجانية\n"
    "/grab &lt;الخدمة&gt; — اختيار أحدث رقم مجاني تلقائيًا\n"
    "/freefile &lt;الخدمة&gt; — الأرقام المجانية كملف نصي\n"
    "/pool — الأرقام العامة المجانية (قائمة قصيرة)\n"
    "/sims — شرائحك الخاصة\n"
    "/addsim &lt;الرقم&gt; [الخدمات] — تسجيل شريحة تملكها\n"
    "/delsim &lt;الرقم&gt; — حذف شريحة\n"
    "/help — هذه القائمة"
)

ADMIN_HELP = (
    "\n\n<b>الإدارة</b>\n"
    "/grant &lt;chat_id&gt; — السماح لمحادثة (عند OPEN_ACCESS=0)\n"
    "/revoke &lt;chat_id&gt;\n"
    "/users — قائمة المسموح لهم"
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
            except Exception as exc:
                # Exception text can echo a request URL that carries an API key.
                print("provider %s offers failed: %s"
                      % (name, type(exc).__name__), flush=True)
                offers = []
            for o in offers:
                if o.count is None or o.count <= 0:
                    continue
                rows.append((o.price, name, o.country, o.count, p))
        if not rows:
            enabled = ", ".join(self.provider_order()) or "لا شيء"
            missing = [n for n in ("sms-activate", "grizzly", "5sim") if n not in self.prov]
            lines = ["لا توجد عروض متاحة لـ <b>%s</b> حاليًا." % service,
                     "المصادر المفعّلة: %s" % enabled]
            if missing:
                lines.append("مصادر غير مفعّلة (تحتاج مفتاح API): %s" % ", ".join(missing))
            lines.append("جرّب <code>/free %s</code> للأرقام المجانية، أو <code>/sims</code> لشرائحك." % service)
            return "\n".join(lines)
        rows.sort(key=lambda r: (r[0], -r[3]))
        lines = ["<b>%s</b> — %d عرضًا (الأرخص أولًا)" % (service, len(rows))]
        for price, name, country, count, p in rows[:limit]:
            try:
                disp = p.display_country(country) if hasattr(p, "display_country") else country
            except Exception:
                disp = country
            lines.append("• <code>%s | %s | %s</code> — $%.2f · متبقي %d"
                         % (name, disp[:28], country, price, count))
        lines.append("\nللحجز: <code>/buy %s &lt;المصدر&gt; &lt;الدولة&gt;</code>" % service)
        lines.append("استخدم القيمة التي بعد الشرطة الوسطى كـ &lt;الدولة&gt;.")
        return "\n".join(lines)

    def fmt_orders(self, chat_id):
        rows = self.store.recent_orders(chat_id, 12)
        if not rows:
            return "لا توجد طلبات بعد."
        out = ["<b>أحدث الطلبات</b>"]
        for r in rows:
            state = r["state"]
            code = (" — code <b>%s</b>" % r["code"]) if r["code"] else ""
            out.append("#%d %s %s <code>%s</code> [%s]%s"
                       % (r["id"], r["service"], r["provider"], r["phone"], state, code))
        out.append("\n<code>/code &lt;رقم الطلب&gt;</code> للتحديث فورًا.")
        return "\n".join(out)

    # ------------------------------------------------------------- commands
    def cmd_start(self, chat_id, args):
        self.send(chat_id,
                  "بوت أرقام التفعيل جاهز.\n\n" + HELP + "\n\n"
                  "اختر المصدر:\n"
                  "• <b>sms-activate / grizzly / 5sim</b> — مصادر مدفوعة عبر API، أي دولة\n"
                  "• <b>own-sim</b> — شرائح تملكها وتُحوَّل رسائلها من جوالك (مجاني)\n"
                  "• <b>public-pool</b> — صناديق بريد عامة مشتركة (مجاني وغير موثوق)")

    def cmd_services(self, chat_id, args):
        self.send(chat_id, "الخدمات المدعومة: " + ", ".join(SERVICES))

    def cmd_countries(self, chat_id, args):
        if not args:
            return self.send(chat_id, "الاستخدام: /countries &lt;telegram|whatsapp&gt;")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "خدمة غير معروفة. المتاح: " + ", ".join(SERVICES))
        self.tg.typing(chat_id)
        self.send(chat_id, self.fmt_offers(svc))

    def cmd_buy(self, chat_id, args):
        if len(args) < 3:
            return self.send(chat_id, "الاستخدام: /buy &lt;الخدمة&gt; &lt;المصدر&gt; &lt;الدولة&gt;\n"
                                      "مثال: /buy telegram 5sim russia")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "خدمة غير معروفة. المتاح: " + ", ".join(SERVICES))
        self._do_buy(chat_id, svc, args[1].lower(), args[2])

    def _do_buy(self, chat_id, svc, pname, country, note=""):
        p = self.prov.get(pname)
        if not p:
            return self.send(chat_id, "مصدر غير معروف. المتاح: " + ", ".join(self.provider_order()))
        if not p.available():
            return self.send(chat_id, "المصدر %s غير مُهيّأ." % pname)
        try:
            order = p.buy(svc, country)
        except Exception as exc:
            return self.send(chat_id, "تعذّر الشراء: %s" % str(exc)[:200])
        lid = self.store.add_order(chat_id, pname, order.order_id, order.phone,
                                   svc, str(country), order.cost, C.ORDER_TTL)
        extra = (note + "\n") if note else ""
        self.send(chat_id,
                  "%sتم حجز الطلب <b>#%d</b>.\n"
                  "الرقم: <code>%s</code>\n"
                  "الخدمة: %s · المصدر: %s · التكلفة $%.2f\n\n"
                  "أدخل هذا الرقم في التطبيق ثم انتظر — سيصل الكود هنا تلقائيًا. "
                  "أرسل /cancel %d لتحرير الرقم."
                  % (extra, lid, order.phone, svc, pname, order.cost, lid))

    def cmd_free(self, chat_id, args):
        if not args:
            return self.send(chat_id, "الاستخدام: /free &lt;telegram|whatsapp&gt;")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "خدمة غير معروفة. المتاح: " + ", ".join(SERVICES))
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "المصدر المجاني العام معطّل (FREEPOOL_ENABLED=0).")
        self.tg.typing(chat_id)
        offers = p.offers(svc)
        if not offers:
            return self.send(chat_id, "المصادر المجانية لم تُرجع أرقامًا الآن.")
        lines = ["<b>أرقام مجانية — %s</b> (وجدت %d)" % (svc, len(offers))]
        for o in offers[:30]:
            lines.append("• <code>%s</code>" % o.country)
        lines.append("\nلاختيار الأحدث تلقائيًا: <code>/grab %s</code>" % svc)
        lines.append("لحجز رقم محدد: <code>/buy %s public-pool &lt;المفتاح&gt;</code>" % svc)
        self.send(chat_id, "\n".join(lines))

    def cmd_grab(self, chat_id, args):
        if not args:
            return self.send(chat_id, "الاستخدام: /grab &lt;telegram|whatsapp&gt;")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "خدمة غير معروفة. المتاح: " + ", ".join(SERVICES))
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "المصدر المجاني العام معطّل (FREEPOOL_ENABLED=0).")
        self.tg.typing(chat_id)
        try:
            key = p.fresh_key(svc)
        except Exception as exc:
            return self.send(chat_id, "خطأ في المصدر المجاني: %s" % str(exc)[:160])
        if not key:
            return self.send(chat_id, "لا توجد أرقام مجانية متاحة الآن.")
        self._do_buy(chat_id, svc, "public-pool", key, note="تم اختياره تلقائيًا من المصدر المجاني.")

    def cmd_freefile(self, chat_id, args):
        if not args:
            return self.send(chat_id, "الاستخدام: /freefile &lt;telegram|whatsapp&gt;")
        svc = SERVICE_ALIASES.get(args[0].lower())
        if not svc:
            return self.send(chat_id, "خدمة غير معروفة. المتاح: " + ", ".join(SERVICES))
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "المصدر المجاني العام معطّل (FREEPOOL_ENABLED=0).")
        self.tg.typing(chat_id)
        offers = p.offers(svc)
        if not offers:
            return self.send(chat_id, "المصادر المجانية لم تُرجع أرقامًا الآن.")
        rows = ["source,key,number,buy_command"]
        for o in offers:
            src = o.country.split(":", 1)[0]
            rows.append("%s,%s,%s,/buy %s public-pool %s" % (src, o.country, o.country.split(":")[-1], svc, o.country))
        fname = "free-numbers-%s.txt" % svc
        try:
            self.tg.send_document(chat_id, fname, "\n".join(rows) + "\n",
                                  caption="%d رقمًا مجانيًا لـ %s" % (len(offers), svc))
        except Exception as exc:
            return self.send(chat_id, "تعذّر إرسال الملف: %s" % str(exc)[:160])

    def cmd_orders(self, chat_id, args):
        self.send(chat_id, self.fmt_orders(chat_id))

    def cmd_code(self, chat_id, args):
        if len(args) != 1 or not args[0].isdigit():
            return self.send(chat_id, "الاستخدام: /code &lt;رقم الطلب&gt;")
        lid = int(args[0])
        row = self.store.get_order(lid)
        if not row or (row["chat_id"] != chat_id and not self.is_admin(chat_id)):
            return self.send(chat_id, "لا يوجد طلب بهذا الرقم.")
        p = self.prov.get(row["provider"])
        try:
            state, code = p.check(row) if p else ("waiting", None)
        except Exception as exc:
            state, code = "waiting", None
            return self.send(chat_id, "خطأ في التحقق: %s" % str(exc)[:160])
        if code:
            self.store.set_order(lid, state="received", code=code)
            return self.send(chat_id, "كود الطلب #%d: <b>%s</b>" % (lid, code))
        self.send(chat_id, "ما زال قيد الانتظار. الحالة: %s" % state)

    def cmd_cancel(self, chat_id, args):
        if len(args) != 1 or not args[0].isdigit():
            return self.send(chat_id, "الاستخدام: /cancel &lt;رقم الطلب&gt;")
        lid = int(args[0])
        row = self.store.get_order(lid)
        if not row or (row["chat_id"] != chat_id and not self.is_admin(chat_id)):
            return self.send(chat_id, "لا يوجد طلب بهذا الرقم.")
        if row["state"] != "waiting":
            return self.send(chat_id, "الطلب #%d حالته بالفعل %s." % (lid, row["state"]))
        p = self.prov.get(row["provider"])
        ok = False
        try:
            ok = bool(p and p.cancel(row))
        except Exception:
            ok = False
        self.store.set_order(lid, state="canceled")
        self.send(chat_id, "تم تحرير الطلب #%d." % lid if ok else
                  "تم إلغاء الطلب #%d (المصدر لم يؤكد)." % lid)

    def cmd_balance(self, chat_id, args):
        lines = ["<b>الأرصدة</b>"]
        for name in self.provider_order():
            p = self.prov[name]
            try:
                bal = p.balance()
            except Exception:
                bal = 0.0
            lines.append("• %s — $%.2f%s" % (name, bal, "" if p.available() else " (معطّل)"))
        self.send(chat_id, "\n".join(lines))

    def cmd_pool(self, chat_id, args):
        p = self.prov.get("public-pool")
        if not p:
            return self.send(chat_id, "المصدر العام المجاني معطّل (FREEPOOL_ENABLED=0).")
        nums = p.offers("telegram")
        if not nums:
            return self.send(chat_id, "المصدر لم يُرجع أرقامًا الآن (ربما تغيّر تصميم الموقع).")
        lines = ["<b>أرقام عامة مجانية</b> — صناديق مشتركة، والكود قد يكون مستعملًا"]
        for o in nums[:25]:
            lines.append("• <code>%s</code>" % o.country)
        lines.append("\nللحجز: <code>/buy telegram public-pool &lt;الرقم&gt;</code>")
        self.send(chat_id, "\n".join(lines))

    def cmd_sims(self, chat_id, args):
        rows = self.store.list_sims()
        if not rows:
            return self.send(chat_id, "لا توجد شرائح مسجلة. مثال: /addsim +9677xxxxxxx telegram,whatsapp")
        lines = ["<b>شرائحك الخاصة</b>"]
        for r in rows:
            lines.append("• <code>%s</code> — %s" % (r["number"], r["services"]))
        lines.append("\nReserve with: <code>/buy telegram own-sim &lt;number&gt;</code>")
        self.send(chat_id, "\n".join(lines))

    def cmd_addsim(self, chat_id, args):
        if not args:
            return self.send(chat_id, "الاستخدام: /addsim &lt;الرقم&gt; [telegram,whatsapp]")
        num = args[0].strip()
        if not num.startswith("+"):
            num = "+" + num.lstrip("0") if not num.startswith("00") else "+" + num[2:]
        services = args[1].lower() if len(args) > 1 else "telegram,whatsapp"
        self.store.add_sim(num, services, chat_id)
        self.send(chat_id, "تمت إضافة <code>%s</code> لخدمات %s." % (num, services))

    def cmd_delsim(self, chat_id, args):
        if not args:
            return self.send(chat_id, "الاستخدام: /delsim &lt;الرقم&gt;")
        ok = self.store.del_sim(args[0] if args[0].startswith("+") else "+" + args[0])
        self.send(chat_id, "تم الحذف." if ok else "غير موجود في القائمة.")

    def cmd_grant(self, chat_id, args):
        if not self.is_admin(chat_id):
            return
        if not args or not args[0].lstrip("-").isdigit():
            return self.send(chat_id, "الاستخدام: /grant &lt;chat_id&gt;")
        self.store.grant(int(args[0]))
        self.send(chat_id, "تم السماح لـ %s." % args[0])

    def cmd_revoke(self, chat_id, args):
        if not self.is_admin(chat_id):
            return
        if not args or not args[0].lstrip("-").isdigit():
            return self.send(chat_id, "الاستخدام: /revoke &lt;chat_id&gt;")
        self.store.revoke(int(args[0]))
        self.send(chat_id, "تم سحب السماح من %s." % args[0])

    def cmd_users(self, chat_id, args):
        if not self.is_admin(chat_id):
            return
        rows = self.store.allow_list()
        if not rows:
            return self.send(chat_id, "قائمة المسموح لهم فارغة."
                             + (" OPEN_ACCESS=1 أي أن الجميع يستطيع استخدام البوت." if C.OPEN_ACCESS else ""))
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
            return self.send(chat_id, "هذا البوت خاص. اطلب من المالك السماح لمحادثتك: %s"
                             % chat_id)
        if not text.startswith("/"):
            return self.send(chat_id, "أرسل /help لعرض الأوامر.")
        parts = text.split()
        cmd = parts[0][1:].split("@")[0].lower()
        args = parts[1:]
        fn = self.HANDLERS.get(cmd)
        if not fn:
            return self.send(chat_id, "أمر غير معروف. أرسل /help.")
        print("cmd=%s chat=***%s" % (cmd, str(chat_id)[-3:]), flush=True)
        try:
            fn(self, chat_id, args)
        except Exception as exc:
            traceback.print_exc()
            self.send(chat_id, "خطأ: %s" % str(exc)[:200])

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
                                          "لم يصل كود على <code>%s</code> بعد — تم التحويل إلى رقم جديد: <code>%s</code>"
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
                                  "وصل الكود للرقم <code>%s</code>\n<b>%s</b>"
                                  % (row["phone"], code))
                    elif state in ("canceled", "expired"):
                        self.store.set_order(row["id"], state=state)
                        self.send(row["chat_id"],
                                  "انتهى الطلب #%d (%s) بدون كود: %s"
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
                print("telegram error:", type(exc).__name__, flush=True)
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
