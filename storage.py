"""SQLite storage: orders, own-SIM pool, SMS inbox, chat allow-list."""
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id   INTEGER NOT NULL,
  provider  TEXT    NOT NULL,
  order_id  TEXT    NOT NULL,
  phone     TEXT    NOT NULL,
  service   TEXT    NOT NULL,
  country   TEXT    NOT NULL,
  cost      REAL    NOT NULL DEFAULT 0,
  state     TEXT    NOT NULL DEFAULT 'waiting',
  code      TEXT,
  created   INTEGER NOT NULL,
  expires   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sims (
  number   TEXT PRIMARY KEY,
  services TEXT NOT NULL DEFAULT 'telegram,whatsapp',
  chat_id  INTEGER,
  added    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS inbox (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  number TEXT NOT NULL,
  sender TEXT,
  text   TEXT NOT NULL,
  ts     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS allow (
  chat_id INTEGER PRIMARY KEY,
  role    TEXT NOT NULL DEFAULT 'user',
  added   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_number_ts ON inbox(number, ts);
CREATE INDEX IF NOT EXISTS idx_orders_state ON orders(state);
"""


def now() -> int:
    return int(time.time())


from codes import extract_code  # noqa: E402,F401


class Store:
    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            c.commit()
            self._local.c = c
        return c

    # ---------- orders ----------
    def add_order(self, chat_id, provider, order_id, phone, service, country, cost, ttl):
        ts = now()
        c = self.conn()
        cur = c.execute(
            "INSERT INTO orders(chat_id,provider,order_id,phone,service,country,cost,state,created,expires)"
            " VALUES(?,?,?,?,?,?,?,'waiting',?,?)",
            (chat_id, provider, str(order_id), phone, service, country, float(cost or 0), ts, ts + ttl),
        )
        c.commit()
        return cur.lastrowid

    def get_order(self, local_id):
        return self.conn().execute("SELECT * FROM orders WHERE id=?", (local_id,)).fetchone()

    def waiting_orders(self, chat_id=None):
        q = "SELECT * FROM orders WHERE state='waiting'"
        args = ()
        if chat_id is not None:
            q += " AND chat_id=?"
            args = (chat_id,)
        return self.conn().execute(q, args).fetchall()

    def recent_orders(self, chat_id=None, limit=10):
        q = "SELECT * FROM orders"
        args = []
        if chat_id is not None:
            q += " WHERE chat_id=?"
            args.append(chat_id)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return self.conn().execute(q, args).fetchall()

    def rotate_order(self, local_id, order_id, phone, country, ttl):
        """Swap the number behind an existing waiting order (auto-repick)."""
        ts = now()
        c = self.conn()
        c.execute(
            "UPDATE orders SET order_id=?, phone=?, country=?, created=?, expires=? WHERE id=?",
            (str(order_id), phone, str(country), ts, ts + int(ttl), local_id),
        )
        c.commit()

    def set_order(self, local_id, state=None, code=None):
        c = self.conn()
        if state is not None and code is not None:
            c.execute("UPDATE orders SET state=?, code=? WHERE id=?", (state, code, local_id))
        elif state is not None:
            c.execute("UPDATE orders SET state=? WHERE id=?", (state, local_id))
        elif code is not None:
            c.execute("UPDATE orders SET code=? WHERE id=?", (code, local_id))
        c.commit()

    def expire_old(self):
        c = self.conn()
        c.execute("UPDATE orders SET state='expired' WHERE state='waiting' AND expires < ?", (now(),))
        c.commit()

    # ---------- own SIM pool ----------
    def add_sim(self, number, services="telegram,whatsapp", chat_id=None):
        c = self.conn()
        c.execute(
            "INSERT INTO sims(number,services,chat_id,added) VALUES(?,?,?,?)"
            " ON CONFLICT(number) DO UPDATE SET services=excluded.services",
            (number, services, chat_id, now()),
        )
        c.commit()

    def del_sim(self, number):
        c = self.conn()
        cur = c.execute("DELETE FROM sims WHERE number=?", (number,))
        c.commit()
        return cur.rowcount > 0

    def list_sims(self):
        return self.conn().execute("SELECT * FROM sims ORDER BY added DESC").fetchall()

    def get_sim(self, number):
        return self.conn().execute("SELECT * FROM sims WHERE number=?", (number,)).fetchone()

    def sims_for_service(self, service):
        rows = self.list_sims()
        return [r for r in rows if service in (r["services"] or "").lower().split(",")]

    # ---------- inbox ----------
    def add_sms(self, number, sender, text):
        c = self.conn()
        c.execute("INSERT INTO inbox(number,sender,text,ts) VALUES(?,?,?,?)",
                  (number, sender or "", text, now()))
        c.commit()

    def latest_code(self, number, since=0):
        row = self.conn().execute(
            "SELECT * FROM inbox WHERE number=? AND ts>=? ORDER BY id DESC LIMIT 1",
            (number, since - 5),
        ).fetchone()
        if not row:
            return None, None
        return extract_code(row["text"]), row["text"]

    def latest_sms(self, number, limit=5):
        return self.conn().execute(
            "SELECT * FROM inbox WHERE number=? ORDER BY id DESC LIMIT ?", (number, limit)
        ).fetchall()

    # ---------- access ----------
    def allowed(self, chat_id, open_access=True):
        if chat_id in ADMIN_IDS_CACHE:
            return True
        if open_access:
            return True
        return self.conn().execute("SELECT 1 FROM allow WHERE chat_id=?", (chat_id,)).fetchone() is not None

    def grant(self, chat_id, role="user"):
        c = self.conn()
        c.execute("INSERT INTO allow(chat_id,role,added) VALUES(?,?,?)"
                  " ON CONFLICT(chat_id) DO UPDATE SET role=excluded.role", (chat_id, role, now()))
        c.commit()

    def revoke(self, chat_id):
        c = self.conn()
        c.execute("DELETE FROM allow WHERE chat_id=?", (chat_id,))
        c.commit()

    def allow_list(self):
        return self.conn().execute("SELECT * FROM allow ORDER BY added DESC").fetchall()


_ADMIN_IDS_CACHE = set()


def bind_admins(ids):
    _ADMIN_IDS_CACHE.clear()
    _ADMIN_IDS_CACHE.update(ids)
