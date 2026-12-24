"""Free public number pool — multi-source aggregator, no API key needed.

Three public "receive free SMS" sites are merged behind one provider:

  io   receive-sms.io        per-service number list + inbox page per number
  ts   temp-sms.org          inbox page  /sms/<digits>
  fsr  free-sms-receive.com  inbox page  /message/<digits>.html

Caveats (technical, not policy): these inboxes are shared and public, numbers
are recycled constantly and Telegram/WhatsApp reject a good part of them.
Treat this pool as a zero-cost fallback next to own-sim (SIMs you own) and
paid pools — not as a guaranteed route.

Selector layout: every site owns its parser (`parse_*` at the top) so a
redesign on one site only breaks that one source. Env:
  FREEPOOL_ENABLED=1
  FREEPOOL_SOURCES=io,ts,fsr        (default: all three)
  FREEPOOL_BASE=...                 (optional legacy receive-smss.com clone)
"""
import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor

from .base import Provider, Offer, Order, request, extract_code

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HDRS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

TAG_RE = re.compile(r"<[^>]+>")
ENTITIES = (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
            ("&#39;", "'"), ("&#x27;", "'"), ("&quot;", '"'))


def _text(chunk):
    s = TAG_RE.sub(" ", chunk or "")
    for a, b in ENTITIES:
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip()


def _msg(ts, sender, text):
    text = (text or "").strip()
    sender = (sender or "").strip()
    ts = int(ts or 0)
    sig = hashlib.md5(("%d|%s|%s" % (ts, sender, text)).encode("utf-8", "replace")).hexdigest()[:16]
    return {"sig": sig, "ts": ts, "sender": sender, "text": text}


def _parse_dt(s, fmt):
    s = (s or "").strip().replace(" UTC", "")
    try:
        return int(time.mktime(time.strptime(s, fmt)))
    except Exception:
        return 0


def _get(url, timeout=12):
    try:
        out = request(url, headers=HDRS, timeout=timeout)
    except Exception:
        return ""
    return out if isinstance(out, str) else ""


def _get_many(urls, timeout=12):
    urls = list(urls)
    if not urls:
        return []
    with ThreadPoolExecutor(max_workers=min(6, len(urls))) as ex:
        return list(ex.map(lambda u: _get(u, timeout), urls))


# ----------------------------------------------------------------- parsers
IO_ITEM_RE = re.compile(r'<div class="sms-item"[^>]*data-time="(\d+)"', re.I)
IO_FROM_RE = re.compile(r'data-title="From"[^>]*>(.*?)</div>', re.S | re.I)
IO_MSG_RE = re.compile(r'data-title="Message"[^>]*>(.*?)</div>', re.S | re.I)


def parse_receive_sms_io(html):
    """receive-sms.io number page → newest-first list of messages."""
    out = []
    html = html or ""
    marks = list(IO_ITEM_RE.finditer(html))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
        chunk = html[m.end():end]
        tm = IO_MSG_RE.search(chunk)
        if not tm:
            continue
        fm = IO_FROM_RE.search(chunk)
        out.append(_msg(int(m.group(1)), _text(fm.group(1)) if fm else "", _text(tm.group(1))))
    return out


TS_UD_RE = re.compile(r'class="ud">([^<]+)</span>')
TS_SENDER_RE = re.compile(r"<b>([^<]+)</b>")
TS_TEXT_RE = re.compile(r'msg-padding">(.*?)</div>', re.S)


def parse_temp_sms(html):
    """temp-sms.org inbox page → newest-first list of messages."""
    out = []
    for chunk in (html or "").split("hr-bottom-line")[1:]:
        tm = TS_TEXT_RE.search(chunk)
        if not tm:
            continue
        sm = TS_SENDER_RE.search(chunk)
        um = TS_UD_RE.search(chunk)
        ts = _parse_dt(um.group(1) if um else "", "%Y-%m-%d %H:%M:%S")
        out.append(_msg(ts, _text(sm.group(1)) if sm else "", _text(tm.group(1))))
    return out


FSR_ROW = 'class="row border-bottom table-hover'
FSR_SENDER_RE = re.compile(r'class="mobile_hide">([^<]*)</div>')
FSR_TIME_RE = re.compile(r'class="col-xs-0 col-md-2">([^<]*)</div>')
FSR_TEXT_RE = re.compile(r'class="col-xs-12 col-md-8"[^>]*>(.*?)</div>', re.S)


def parse_free_sms_receive(html):
    """free-sms-receive.com inbox page → newest-first list of messages."""
    out = []
    for chunk in (html or "").split(FSR_ROW)[1:]:
        tm = FSR_TEXT_RE.search(chunk)
        if not tm:
            continue
        sm = FSR_SENDER_RE.search(chunk)
        tm2 = FSR_TIME_RE.search(chunk)
        ts = _parse_dt(tm2.group(1) if tm2 else "", "%m/%d/%Y, %I:%M:%S %p")
        out.append(_msg(ts, _text(sm.group(1)) if sm else "", _text(tm.group(1))))
    return out


# legacy single-site scraper (receive-smss.com layout)
NUMBER_LINK_RE = re.compile(r'href=["\']/sms/(\d{7,15})/?["\']')
TEXT_BLOCK_RE = re.compile(r'>([^<>]{8,400})<')


# ----------------------------------------------------------------- sources
class Source:
    key = "src"
    label = "src"

    def numbers(self, service):
        """Return [(digits, hint)] — hint = inbox page url when known."""
        return []

    def messages(self, digits, hint=None):
        return []


class ReceiveSmsIo(Source):
    key = "io"
    label = "receive-sms.io"
    base = "https://receive-sms.io"

    def __init__(self):
        self._slugs = {}
        self._post_ids = {}

    def _scan(self, url):
        html = _get(url)
        out = []
        for slug, digits in re.findall(r"/temporary-numbers/([a-z0-9-]+)/(\d+)/", html or ""):
            self._slugs[digits] = slug
            out.append((digits, "%s/temporary-numbers/%s/%s/" % (self.base, slug, digits)))
        return out

    def numbers(self, service):
        urls = ["%s/services/%s/" % (self.base, service), self.base + "/"]
        pages = _get_many(urls)
        seen, out = set(), []
        for html in pages:
            for slug, digits in re.findall(r"/temporary-numbers/([a-z0-9-]+)/(\d+)/", html or ""):
                if digits in seen:
                    continue
                seen.add(digits)
                self._slugs[digits] = slug
                out.append((digits, "%s/temporary-numbers/%s/%s/" % (self.base, slug, digits)))
        return out

    def _url_for(self, digits):
        slug = self._slugs.get(digits)
        if not slug:
            for svc in ("telegram", "whatsapp"):
                self.numbers(svc)
            slug = self._slugs.get(digits)
        if not slug:
            return None
        return "%s/temporary-numbers/%s/%s/" % (self.base, slug, digits)

    def messages(self, digits, hint=None):
        url = hint or self._url_for(digits)
        if not url:
            return []
        html = _get(url)
        if not html:
            return []
        m = re.search(r"const\s+postId\s*=\s*(\d+)", html)
        if m:
            self._post_ids[digits] = m.group(1)
        msgs = parse_receive_sms_io(html)
        return msgs


class TempSmsOrg(Source):
    key = "ts"
    label = "temp-sms.org"
    base = "https://temp-sms.org"

    def numbers(self, service):
        html = _get(self.base + "/")
        seen, out = set(), []
        for digits in re.findall(r'/sms/(\d{8,15})', html or ""):
            if digits in seen:
                continue
            seen.add(digits)
            out.append((digits, "%s/sms/%s" % (self.base, digits)))
        return out

    def messages(self, digits, hint=None):
        url = hint or ("%s/sms/%s" % (self.base, digits))
        return parse_temp_sms(_get(url))


class FreeSmsReceive(Source):
    key = "fsr"
    label = "free-sms-receive.com"
    base = "https://www.free-sms-receive.com"

    def numbers(self, service):
        urls = [self.base + "/", self.base + "/phone/2.html", self.base + "/phone/3.html"]
        seen, out = set(), []
        for html in _get_many(urls):
            for digits in re.findall(r'/message/(\d{8,15})\.html', html or ""):
                if digits in seen:
                    continue
                seen.add(digits)
                out.append((digits, "%s/message/%s.html" % (self.base, digits)))
        return out

    def messages(self, digits, hint=None):
        url = hint or ("%s/message/%s.html" % (self.base, digits))
        return parse_free_sms_receive(_get(url))


class LegacyReceiveSmss(Source):
    """Old receive-smss.com layout, kept for configurable FREEPOOL_BASE clones."""
    key = "legacy"
    label = "receive-smss"

    def __init__(self, base):
        self.base = base.rstrip("/")

    def numbers(self, service):
        html = _get(self.base + "/")
        return [(n, "%s/sms/%s/" % (self.base, n)) for n in NUMBER_LINK_RE.findall(html or "")]

    def messages(self, digits, hint=None):
        html = _get(hint or ("%s/sms/%s/" % (self.base, digits)))
        out = []
        for chunk in TEXT_BLOCK_RE.findall(html or "")[:200]:
            code = extract_code(chunk)
            if code:
                out.append(_msg(0, "", chunk))
                break
        return out


DEFAULT_SOURCES = ("io", "ts", "fsr")
SOURCE_CLASSES = {"io": ReceiveSmsIo, "ts": TempSmsOrg, "fsr": FreeSmsReceive}


# ----------------------------------------------------------------- provider
class FreePool(Provider):
    """Aggregates public inboxes. `country` key = "<source>:<digits>"."""

    name = "public-pool"
    label = "public-pool"

    def __init__(self, sources=None, legacy_base=None):
        keys = [k.strip() for k in (sources or DEFAULT_SOURCES) if k and k.strip()]
        self.sources = {}
        self.order_keys = []
        for k in keys:
            cls = SOURCE_CLASSES.get(k)
            if cls:
                self.sources[k] = cls()
                self.order_keys.append(k)
        if legacy_base:
            self.sources["legacy"] = LegacyReceiveSmss(legacy_base)
            self.order_keys.append("legacy")
        self._hints = {}          # (key, digits) -> inbox url
        self._cache = {}          # (key, digits) -> (ts, msgs)
        self._seen = {}           # order_id -> watermark sig

    # ---- helpers
    def available(self):
        return bool(self.sources)

    def balance(self):
        return 0.0

    def display_country(self, key):
        key = str(key)
        src, _, digits = key.partition(":")
        return "%s %s" % (src, ("+" + digits) if digits else "")

    def _source(self, key):
        return self.sources.get(key) or (self.sources[self.order_keys[0]] if self.order_keys else None)

    def _messages(self, skey, digits, hint=None, max_age=4.0, force=False):
        ck = (skey, digits)
        cached = self._cache.get(ck)
        if cached and not force and (time.time() - cached[0]) < max_age:
            return cached[1]
        src = self._source(skey)
        if not src:
            return []
        try:
            msgs = src.messages(digits, hint) or []
        except Exception:
            msgs = []
        msgs = sorted(msgs, key=lambda m: m.get("ts") or 0, reverse=True)
        self._cache[ck] = (time.time(), msgs)
        return msgs

    # ---- provider API
    def offers(self, service):
        out = []
        seen = set()
        for skey in self.order_keys:
            src = self.sources[skey]
            try:
                nums = src.numbers(service) or []
            except Exception:
                nums = []
            for digits, hint in nums[:60]:
                digits = re.sub(r"\D", "", str(digits))
                if not digits or digits in seen:
                    continue
                seen.add(digits)
                self._hints[(skey, digits)] = hint
                out.append(Offer(self.name, service, "%s:%s" % (skey, digits), 0.0, 1))
        return out

    def country_numbers(self, skey):
        src = self.sources.get(skey)
        if not src:
            return []
        try:
            return src.numbers("telegram") or []
        except Exception:
            return []

    def buy(self, service, country):
        key = str(country).strip()
        skey, _, digits = key.partition(":")
        if not digits:
            skey, digits = (self.order_keys[0] if self.order_keys else "io"), key
        digits = re.sub(r"\D", "", digits)
        if not digits:
            raise RuntimeError("bad number")
        if skey not in self.sources:
            raise RuntimeError("unknown free source: %s" % skey)
        msgs = self._messages(skey, digits, self._hints.get((skey, digits)), force=True)
        wm = msgs[0]["sig"] if msgs else ""
        oid = "%s:%s@%s" % (skey, digits, wm)
        self._seen[oid] = wm
        return Order(self.name, oid, "+" + digits, service, "%s:%s" % (skey, digits), 0.0)

    def check(self, order):
        oid = str(order["order_id"])
        head, _, wm = oid.partition("@")
        skey, _, digits = head.partition(":")
        msgs = self._messages(skey, digits, self._hints.get((skey, digits)), force=True)
        if not msgs:
            return "waiting", None
        for m in msgs[:8]:
            if m["sig"] == wm:
                break
            code = extract_code(m["text"])
            if code:
                return "received", code
        return "waiting", None

    def cancel(self, order):
        oid = str(order["order_id"])
        self._seen.pop(oid, None)
        return True

    # ---- auto-pick
    def fresh_key(self, service, probe=10):
        """Pick the number with the most recent message across all sources."""
        cands = []
        for skey in self.order_keys:
            src = self.sources[skey]
            try:
                nums = src.numbers(service) or []
            except Exception:
                nums = []
            for digits, hint in nums[:probe]:
                digits = re.sub(r"\D", "", str(digits))
                if not digits:
                    continue
                self._hints[(skey, digits)] = hint
                cands.append((skey, digits, hint))
        if not cands:
            return None
        with ThreadPoolExecutor(max_workers=min(8, len(cands))) as ex:
            jobs = [ex.submit(self._messages, s, d, h, 4.0, True) for s, d, h in cands]
            results = []
            for (s, d, h), job in zip(cands, jobs):
                try:
                    results.append((s, d, job.result()))
                except Exception:
                    results.append((s, d, []))
        best, best_ts = None, -1
        for s, d, msgs in results:
            ts = msgs[0]["ts"] if msgs else 0
            if ts > best_ts:
                best, best_ts = (s, d), ts
        if not best:
            return None
        return "%s:%s" % best
