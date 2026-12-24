"""Runtime configuration (env driven, no external deps)."""
import os

def _env(name, default=""):
    return (os.environ.get(name) or default).strip()

# --- Telegram ---
BOT_TOKEN = _env("BOT_TOKEN")
ADMIN_IDS = {int(x) for x in _env("ADMIN_IDS").replace(" ", "").split(",") if x}
# 1 = any Telegram user may use the bot, 0 = only allow-listed chats
OPEN_ACCESS = _env("OPEN_ACCESS", "1") == "1"

# --- storage ---
DB_PATH = _env("DB_PATH", "otpbot.sqlite3")

# --- provider keys (leave empty to disable that provider) ---
SMSACTIVATE_KEY = _env("SMSACTIVATE_KEY")
SMSACTIVATE_URL = _env("SMSACTIVATE_URL", "https://api.sms-activate.org/stubs/handler_api.php")
GRIZZLY_KEY = _env("GRIZZLY_KEY")
GRIZZLY_URL = _env("GRIZZLY_URL", "https://api.grizzlysms.com/stubs/handler_api.php")
FIVESIM_KEY = _env("FIVESIM_KEY")
FIVESIM_URL = _env("FIVESIM_URL", "https://5sim.net/v1")

# free public inbox pool (scraped, no key; unstable by nature)
FREEPOOL_ENABLED = _env("FREEPOOL_ENABLED", "1") == "1"
FREEPOOL_SOURCES = [x.strip() for x in _env("FREEPOOL_SOURCES", "io,ts,fsr").split(",") if x.strip()]
# optional extra site with the old receive-smss.com /sms/<number>/ layout
FREEPOOL_BASE = _env("FREEPOOL_BASE")

# --- own-SIM gateway (Android phone / modem forwards SMS here) ---
GATEWAY_HOST = _env("GATEWAY_HOST", "0.0.0.0")
GATEWAY_PORT = int(_env("GATEWAY_PORT", "8080"))
GATEWAY_TOKEN = _env("GATEWAY_TOKEN")   # if set, sender must send X-Gateway-Token
GATEWAY_ENABLED = _env("GATEWAY_ENABLED", "1") == "1"

# --- runtime ---
POLL_INTERVAL = int(_env("POLL_INTERVAL", "6"))     # seconds between order checks
ORDER_TTL = int(_env("ORDER_TTL", "900"))           # seconds a number stays reserved
TG_LONGPOLL = int(_env("TG_LONGPOLL", "30"))
USAGE = _env("USAGE", "paid")  # informational only
