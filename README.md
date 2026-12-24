# OTP Number Bot (Telegram + WhatsApp, multi-country)

A single Python Telegram bot that reserves numbers across several sources, feeds them to
Telegram/WhatsApp, watches for the activation SMS and pushes the code back to the chat.

Zero third-party dependencies — Python 3.9+ and stdlib only.

```
otpbot/
  bot.py                  entry point: Telegram long-poll loop + order poller
  tg.py                   tiny Bot API client (sendMessage / getUpdates)
  storage.py              SQLite: orders, own-SIM pool, SMS inbox, allow-list
  config.py               env config
  gateway.py              HTTP webhook: phone/modem forwards SMS here (own SIMs)
  providers/
    base.py               Provider interface + HTTP helper + code regex
    smsactivate.py        sms-activate.org API v1 (also grizzly / sms-man clones)
    fivesim.py            5sim.net API v1
    localsim.py           own SIMs (free) — reads the local inbox
    freepool.py           public "free receive SMS" site scraper (free, unreliable)
  .env.example
  Dockerfile
  run.sh
```

## اللغة

ردود البوت بالعربية بالكامل (الأوامر نفسها تبقى بالإنجليزية كما في الجدول أدناه).

## 1. Quick start

```bash
# 1) create a bot with @BotFather, copy the token
cd otpbot
cp .env.example .env
# edit .env → BOT_TOKEN=..., ADMIN_IDS=<your numeric chat id>
pip install -r requirements.txt   # (nothing to install)
./run.sh
```

Then message the bot: `/start` → `/countries telegram` → `/buy telegram 5sim russia`.

Docker:

```bash
docker build -t otpbot .
docker run -d --env-file .env -p 8080:8080 -v $PWD/data:/app/data otpbot
```

## 2. Commands

| command | what it does |
|---|---|
| `/services` | telegram, whatsapp |
| `/countries <service>` | live offers from every configured provider, cheapest first, with price + stock |
| `/buy <service> <provider> <country>` | reserve a number, starts watching for the code |
| `/orders` | active + recent orders, with codes |
| `/code <order#>` | force a refresh of one order right now |
| `/cancel <order#>` | release/cancel the number |
| `/balance` | balance of every provider |
| `/free <service>` | list free numbers from all three free sources |
| `/grab <service>` | auto-pick the freshest free number |
| `/freefile <service>` | free numbers as a .txt file |
| `/pool` | list free public numbers |
| `/sims` `/addsim <num> [services]` `/delsim <num>` | manage your own-SIM pool |
| `/grant <chat_id>` `/revoke <chat_id>` `/users` | admin allow-list (when `OPEN_ACCESS=0`) |

The background poller checks every waiting order every `POLL_INTERVAL` seconds and posts
`Code received for +... <code>` the moment the SMS lands.

## 3. Number sources (adapters)

### 3.1 sms-activate.org / grizzly / clones (paid)
Set `SMSACTIVATE_KEY` (and optionally `GRIZZLY_KEY`). Endpoint is the classic
`handler_api.php` API: `getBalance`, `getCountries`, `getPrices`, `getNumberV2`,
`getStatus`, `setStatus`. Country key = numeric country id from `/countries`.

### 3.2 5sim.net (paid)
Set `FIVESIM_KEY`. Uses `Bearer` auth: `/user/profile`, `/guest/prices?product=`,
`/user/buy/activation/{country}/any/{product}`, `/user/check/{id}`,
`/user/cancel/{id}`. Country key = 5sim country slug (`russia`, `indonesia`, …).

### 3.3 own-sim (free — SIMs you physically own)
This is the only genuinely "free" route that actually works consistently.

1. Put your SIMs in phones (or a GSM modem / SIM box).
2. An Android SMS-forwarder app posts every incoming SMS to
   `http://<your-host>:8080/sms` as JSON or form data:
   ```json
   {"number":"+98912xxxxxxx","text":"Telegram code: 12345","sender":"Telegram"}
   ```
   Works with Tasker (`HTTP Request` action on `SMS_RECEIVED` profile), MacroDroid,
   "SMS Gateway" style apps, or a 10-line Termux script using `termux-sms-list`.
3. Register the number once: `/addsim +98912xxxxxxx telegram,whatsapp`
4. `/buy telegram own-sim +98912xxxxxxx` → bot watches the inbox for the next code.

If `GATEWAY_TOKEN` is set, requests must carry `X-Gateway-Token: <token>` (or `?token=`).
Expose the port through Cloudflare Tunnel / ngrok if the phone and bot are not on the
same LAN. `GET /health` for a liveness check.

### 3.4 public-pool (free — shared inbox scraper, 3 sources merged)
`FREEPOOL_ENABLED=1` (on by default) aggregates three public "receive SMS" sites, each
with its own parser so a redesign on one only breaks that one:

| key | site | inbox page |
|---|---|---|
| `io` | receive-sms.io | `/temporary-numbers/<country>/<number>/` |
| `ts` | temp-sms.org | `/sms/<number>` |
| `fsr` | free-sms-receive.com | `/message/<number>.html` |

Env: `FREEPOOL_SOURCES=io,ts,fsr` (pick any subset), `FREEPOOL_BASE` (optional extra
site with the old receive-smss.com `/sms/<number>/` layout).

Commands that use it:
* `/free <service>` — list every free number found across the three sites
* `/grab <service>` — auto-pick the freshest number (one with the most recent SMS)
* `/freefile <service>` — the same list as a .txt file (CSV: source,key,number,command)
* `/pool` — short list of free numbers
* `/buy <service> public-pool <key>` — reserve a specific one (key = `io:123...`)

Free orders auto-swap: if no code lands within 75 s the poller picks a fresher number
automatically and messages you the new number (max 4 swaps, then it keeps waiting).

These inboxes are public, numbers are reused thousands of times and a good part is
already blocked by Telegram/WhatsApp — zero-cost fallback, not a guaranteed route.

## 4. Research notes

### 4.1 Existing bots / libraries
There is no shortage of wrappers — two families:

* **API-wrapper bots** — GitHub is full of `sms-activate-bot` / `5sim-bot` / `smspool-bot`
  style Telegram bots and Python/Node SDKs for those APIs. They all do the same thing this
  one does: call the provider's `buy` → poll `getStatus` → print the code. The provider
  APIs are documented publicly (sms-activate `handler_api.php`, 5sim `/v1` docs,
  smspool `/request/*`, smsbower, vak-sms, sms-man, onlinesim, grizzlysms — same
  `handler_api.php` shape as sms-activate).
* **Open-source SMS gateways** — for the own-SIM route: Android SMS-forwarder apps
  (Tasker, MacroDroid, "SMS Gateway" apps), `termux-sms-list` scripts, gammu / Gammu SMSD
  for modems, and GoIP/GSM-box web panels for SIM farms (8–32 ports).

None of them can invent numbers; they are all front-ends over the same two capabilities:
either you own the SIM, or you buy a rental from a pool that owns it.

### 4.1.1 Concrete repos (checked 2026-12, most are old/unmaintained)
| repo | lang | note |
|---|---|---|
| `Vaysi/virtual-phone-telegram-bot` | PHP | sms-activate based, with payments + admin panel (2021) |
| `3not/telegram-bot-for-sms-activate.ru` | PHP | minimal sms-activate bot (2016) |
| `VirtualPhoneNumber/sms-activate.bot` | — | sms-activate.bot site mirror |
| `BreezDev/E-Sim-Telegram-Bot` | Python | Telegram bot on top of 5sim.net API (2024) |
| `Hass1000/5sim-discord-bot` | Python | the same idea for Discord |
| `AioSmsProviders/aiosmsactivate` | Python | asyncio wrapper for the sms-activate API |
| `Anning01/async-smsactivate` | Python | another sms-activate client lib |
| `TienLe166/TelegramRegBot` | — | auto signup bot using sms-activate.io |
| `zile42O/instagram-generator` | Python | account generator with sms-activate + proxies |
| `mcmillanmichael2269-lgtm/G-bot-Gmail-Creator` | — | Gmail automation with 5sim integration |

Search terms that surface more:
`sms-activate telegram bot`, `5sim bot`, `sms-activate api python`, `gbot / account generator`.

This build is newer than all of the above: no vendor lock-in (4 adapters behind one
interface), single file of dependencies (none), and it ships the own-SIM gateway that
the GitHub projects don't have.

### 4.2 Every route to "receive the code"
Ranked by how well it actually works for Telegram/WhatsApp:

1. **Own SIM + SMS forwarding** — highest success rate, zero cost per code, but
   Telegram limits how many accounts one number can verify and WhatsApp blocks numbers
   that are already on WhatsApp. Each SIM = one/several accounts, lifetime.
2. **GSM gateway / SIM box (GoIP, EJoin, 8–32 port)** — same as above at scale, one
   device holds many SIMs and forwards SMS to an HTTP endpoint (most boxes have a
   "SMS forward to URL" setting). This is what commercial "number farms" run.
3. **API resellers (sms-activate, 5sim, smspool, …)** — you rent a number for 5–30 min.
   Cheap, country-selectable, but quality varies per service; 5sim/sms-activate expose
   `count` per country so `/countries` shows what is actually in stock. Rentals can be
   cancelled for a refund if no SMS arrives (`/cancel`).
4. **VoIP/DID numbers with SMS capability** — Twilio/Vonage/Telnyx DIDs, or country-
   specific SMS-enabled numbers. Telegram and WhatsApp usually reject VoIP ranges, so
   expect low success; some carriers' mobile ranges still pass.
5. **Shared free inbox sites** — public numbers with a public inbox. Free, burnt within
   minutes, mostly blocked. Useful as a smoke test only.
6. **"Exploit" routes** — in practice these all reduce to *getting control of the SMS
   path of a number you do not own*. Realistically seen in the wild:
   * **SS7 / signalling access** — with a signalling connection you can `SRI-SM` the
     subscriber and receive the `MT-FSM` (the OTP SMS) directly, `SRI` gives the
     serving MSC/IMSI. Grey-market SS7 access is sold, but it needs the target's MSISDN
     and the operator-level signalling permission is illegal almost everywhere; quality
     is erratic and it is not something a self-hosted bot can "call an API" for reliably.
   * **SIM swap via carrier social engineering** — requires the victim's personal data
     and a carrier-representative conversation; cannot be automated in a bot, and modern
     carriers require port-out PINs / in-store ID.
   * **eSIM / OTP-portal hijack** — needs carrier account credentials or an existing
     session on the target number (i.e. you already have the code).
   * **Android malware / accessibility-service SMS grabbers** — a botnet model: the
     "bot" manages infected devices, not numbers. This is a different project (RAT /
     device admin / notification listener), and it captures OTPs for numbers whose SIMs
     are in those devices.
   * **OTP phishing / reverse-proxy (Evilginx-style) pages** — doesn't receive an SMS at
     all; it relays a live login session between victim and the real service and grabs
     the code in transit. Again — a web panel, not a number bot.

   Bottom line: there is no public "exploit" that lets a bot receive OTPs for arbitrary
   numbers; every working implementation is one of 1–5 above. This build implements 1, 3,
   4-adjacent (through providers) and 5, and leaves the door open for a GSM-box webhook
   (it is just an HTTP POST to `/sms`).

### 4.3 Per-service notes (2026)
* **Telegram**: one number can create a few accounts before it gets flagged; numbers
  bought from pools are often already used → `PHONE_NUMBER_BANNED` / "This phone number
  is banned". Prefer a number from a country with clean stock, and prefer a fresh SIM.
  Login on an existing account can also be done via QR / session, which avoids SMS
  entirely.
* **WhatsApp**: registration is stricter — VoIP and heavily-used ranges fail with
  "This phone number is not allowed" / "too many attempts". Needs a number that can
  actually receive an SMS and has not been on WhatsApp before.
* Numbers sold as "Telegram-only" / "WhatsApp-only" are priced differently for a reason.

## 5. Operational notes
* `ORDER_TTL` (default 900 s) is how long an order stays "waiting" before it is marked
  expired; cancel before that if the provider allows refunds.
* Keep the SQLite file (`DB_PATH`) on persistent storage — orders and the SMS inbox live
  there, and the gateway writes into the same file.
* `OPEN_ACCESS=0` + `/grant <chat_id>` turns the bot into a private tool; `ADMIN_IDS`
  always has access plus `/grant`, `/revoke`, `/users`.
* The gateway and the bot are the same process — run one instance per database file.

## 6. What was verified in this build
* All modules compile under Python 3.12 (`py_compile` clean).
* Offline smoke test: storage round-trip, own-SIM buy→check flow with a simulated
  gateway POST, code extraction from real Telegram/WhatsApp style SMS bodies.
* Live provider calls need your keys; nothing was purchased during testing. Run
  `/balance` after adding keys to confirm the endpoints answer from your server.

## 7. Free hosting options
The bot is one process, ~50 MB RAM, stdlib only — it runs on anything:

* **Oracle Cloud Always Free** (ARM 4 core / 24 GB) — best free VPS; open the gateway port
  in the security list.
* **Any free-tier container host** (Koyeb, Render, Fly, Railway trial) — set the env vars
  and expose port 8080 for the gateway. Note some free tiers sleep idle services, which
  will pause a long-poll bot.
* **An old Android phone + Termux** — `pkg install python`, run the bot there, and the
  same device can be the SIM gateway (`termux-sms-list` loop → POST to
  `http://127.0.0.1:8080/sms`). This is the cheapest fully self-contained setup: bot +
  own SIMs on one device, no public port needed if the gateway runs locally.
* **Your own PC behind Cloudflare Tunnel / ngrok** — tunnel only needed if the phone
  forwarding SMS is not on the same LAN.

Nothing in the code needs a paid server; the only paid part is provider API credit if
you use sms-activate/5sim.
