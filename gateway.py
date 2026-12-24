"""SMS webhook server for the own-SIM pool.

Point an Android SMS-forwarder app (SMS Gateway / Tasker / Termux webhook)
at http://<host>:<port>/sms. Every forwarded message lands in the local
`inbox` table, and the bot's own-sim provider picks the code out of it.

Accepted payloads (any one):
  JSON  {"number": "+98...", "text": "code 12345", "sender": "Telegram"}
  form  number=+98...&text=...&sender=...
  GET   /sms?number=+98...&text=...

Auth: if GATEWAY_TOKEN is set, callers must send header
`X-Gateway-Token: <token>` or query `?token=<token>`.
"""
import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config as C
from storage import Store


def _norm_number(num: str) -> str:
    num = (num or "").strip().replace(" ", "").replace("-", "")
    if num.startswith("00"):
        num = "+" + num[2:]
    if num and not num.startswith("+"):
        num = "+" + num
    return num


def make_handler(store: Store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "otpbot-gateway/1.0"

        def _json(self, code, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _auth_ok(self, query):
            if not C.GATEWAY_TOKEN:
                return True
            return (self.headers.get("X-Gateway-Token") == C.GATEWAY_TOKEN
                    or (query.get("token") or [""])[0] == C.GATEWAY_TOKEN)

        def _store(self, data):
            # case-insensitive keys: Twilio/Vonage/Telnyx webhooks use Body/To/From
            d = {str(k).strip().lower(): v for k, v in (data or {}).items()}
            text = d.get("text") or d.get("message") or d.get("body") or ""
            if "body" in d or "to" in d:
                number = d.get("to") or d.get("number") or d.get("phone") or ""
                sender = d.get("from") or d.get("sender") or ""
            else:
                number = d.get("number") or d.get("phone") or d.get("from") or ""
                sender = d.get("sender") or d.get("fromname") or ""
            number = _norm_number(number)
            if not number or not text:
                return False, "number and text required"
            store.add_sms(number, sender, text)
            return True, number

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path in ("/", "/health"):
                return self._json(200, {"ok": True, "service": "otpbot-gateway"})
            if u.path == "/sms":
                if not self._auth_ok(q):
                    return self._json(401, {"ok": False, "error": "bad token"})
                data = {k: v[0] for k, v in q.items()}
                ok, info = self._store(data)
                return self._json(200 if ok else 400, {"ok": ok, "info": info})
            return self._json(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path != "/sms":
                return self._json(404, {"ok": False, "error": "not found"})
            if not self._auth_ok(q):
                return self._json(401, {"ok": False, "error": "bad token"})
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            ctype = (self.headers.get("Content-Type") or "").lower()
            try:
                if "application/json" in ctype:
                    data = json.loads(raw.decode("utf-8", "replace") or "{}")
                elif "application/x-www-form-urlencoded" in ctype:
                    data = {k: v[0] for k, v in urllib.parse.parse_qs(
                        raw.decode("utf-8", "replace")).items()}
                else:
                    data = {}
                    try:
                        data = json.loads(raw.decode("utf-8", "replace") or "{}")
                    except Exception:
                        data = {k: v[0] for k, v in urllib.parse.parse_qs(
                            raw.decode("utf-8", "replace")).items()}
            except Exception as exc:
                return self._json(400, {"ok": False, "error": f"bad payload: {exc}"})
            ok, info = self._store(data if isinstance(data, dict) else {})
            return self._json(200 if ok else 400, {"ok": ok, "info": info})

        def log_message(self, fmt, *args):
            return  # keep stdout clean

    return Handler


def serve(store: Store, host=None, port=None):
    host = host or C.GATEWAY_HOST
    port = int(port or C.GATEWAY_PORT)
    httpd = ThreadingHTTPServer((host, port), make_handler(store))
    httpd.serve_forever()


if __name__ == "__main__":
    serve(Store(C.DB_PATH))
