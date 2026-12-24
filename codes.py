"""Shared OTP extraction from SMS bodies."""
import re

CODE_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")
GROUPED_RE = re.compile(r"(?<!\d)(\d{3})[-\s](\d{3})(?!\d)")


def extract_code(text):
    """Pull the most plausible numeric OTP out of an SMS body."""
    if not text:
        return None
    # WhatsApp style: 482-916
    m = GROUPED_RE.search(text)
    if m:
        return m.group(1) + m.group(2)
    found = CODE_RE.findall(text)
    if not found:
        return None
    for n in (6, 5, 4, 8, 7):
        for c in found:
            if len(c) == n:
                return c
    return max(found, key=len)
