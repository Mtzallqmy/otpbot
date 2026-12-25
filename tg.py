"""Zero-dependency Telegram Bot API client (long polling)."""
import json
import os
import re
import socket
import urllib.error
import urllib.request
import uuid


def _prefer_ipv4() -> None:
    """Resolve names to IPv4 first.

    On hosts whose IPv6 route is broken, connecting to an AAAA address hangs
    until the socket times out, which is how a bot stops answering updates.
    Set OTP_FORCE_IPV4=0 to keep the system default.
    """
    if os.environ.get("OTP_FORCE_IPV4", "1") != "1":
        return
    original = socket.getaddrinfo

    def ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
        try:
            infos = original(host, port, socket.AF_INET, type, proto, flags)
            if infos:
                return infos
        except socket.gaierror:
            pass
        return original(host, port, family, type, proto, flags)

    socket.getaddrinfo = ipv4_first


_prefer_ipv4()


_TOKEN_RE = re.compile(r"bot[0-9]{6,}:[A-Za-z0-9_-]{20,}")


def _scrub(text: str, limit: int = 200) -> str:
    """Keep logged error text, but never a bot token or a credential-bearing URL."""
    return _TOKEN_RE.sub("bot<redacted>", text)[:limit]


class TelegramError(RuntimeError):
    pass


class TG:
    def __init__(self, token):
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}/"
        self.offset = 0

    def call(self, method, _http_timeout=60, **params):
        data = json.dumps(params).encode("utf-8")
        req = urllib.request.Request(
            self.base + method, data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=_http_timeout) as r:
                payload = json.load(r)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise TelegramError(f"{method}: HTTP {exc.code} {body[:300]}")
        if not payload.get("ok"):
            raise TelegramError(f"{method}: {payload.get('description')}")
        return payload.get("result")

    def get_updates(self, timeout=30):
        try:
            res = self.call("getUpdates", _http_timeout=timeout + 25,
                            offset=self.offset, timeout=timeout,
                            allowed_updates=["message", "callback_query"])
        except Exception as exc:
            # Never swallow this: a rejected poll (bad token, 409 conflict from a
            # second poller, network failure) is exactly why a bot goes silent.
            print("getUpdates failed: %s: %s" % (type(exc).__name__, _scrub(str(exc))),
                  flush=True)
            return []
        if not isinstance(res, list):
            return []
        for upd in res:
            self.offset = max(self.offset, int(upd["update_id"]) + 1)
        return res

    def send(self, chat_id, text, reply_to=None, parse="HTML"):
        payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if parse:
            payload["parse_mode"] = parse
        if reply_to:
            payload["reply_to_message_id"] = reply_to
        try:
            return self.call("sendMessage", **payload)
        except TelegramError:
            # HTML parse errors → resend as plain text
            payload.pop("parse_mode", None)
            return self.call("sendMessage", **payload)

    def send_document(self, chat_id, filename, content, caption=""):
        """Upload a small text file (multipart/form-data, stdlib only)."""
        if isinstance(content, str):
            content = content.encode("utf-8")
        boundary = "----otpbot" + uuid.uuid4().hex
        parts = []
        for key, val in (("chat_id", str(chat_id)), ("caption", caption or "")):
            if key == "caption" and not val:
                continue
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, key, val)).encode())
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"document\"; "
                      "filename=\"%s\"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
                      % (boundary, filename)).encode())
        parts.append(content)
        parts.append(("\r\n--%s--\r\n" % boundary).encode())
        body = b"".join(parts)
        req = urllib.request.Request(
            self.base + "sendDocument", data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                payload = json.load(r)
        except urllib.error.HTTPError as exc:
            raise TelegramError("sendDocument: HTTP %d %s" % (exc.code, exc.read()[:200]))
        if not payload.get("ok"):
            raise TelegramError("sendDocument: %s" % payload.get("description"))
        return payload.get("result")

    def typing(self, chat_id):
        try:
            self.call("sendChatAction", chat_id=chat_id, action="typing")
        except Exception:
            pass
