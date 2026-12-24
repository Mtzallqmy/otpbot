"""Provider registry — builds every configured adapter in priority order."""
import config as C

from .base import Provider, Offer, Order, extract_code  # noqa: F401
from .smsactivate import SmsActivate
from .fivesim import FiveSim
from .localsim import LocalSim
from .freepool import FreePool


def build(store):
    """Return {name: provider} ordered by priority (cheapest/first used)."""
    out = {}

    if C.SMSACTIVATE_KEY:
        out["sms-activate"] = SmsActivate(C.SMSACTIVATE_KEY, C.SMSACTIVATE_URL, "sms-activate")
    if C.GRIZZLY_KEY:
        out["grizzly"] = SmsActivate(C.GRIZZLY_KEY, C.GRIZZLY_URL, "grizzly")
    if C.FIVESIM_KEY:
        out["5sim"] = FiveSim(C.FIVESIM_KEY, C.FIVESIM_URL)

    # free sources always present
    out["own-sim"] = LocalSim(store)
    if C.FREEPOOL_ENABLED:
        out["public-pool"] = FreePool(C.FREEPOOL_SOURCES, C.FREEPOOL_BASE or None)

    return out
