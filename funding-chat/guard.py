"""Keeps sensitive numbers out of the saved chats, and keeps strangers from running up the bill."""
import re
import time
from collections import defaultdict, deque

HIDDEN = "[number removed]"

_LABELLED = re.compile(
    r"(?i)\b((?:ssn|social(?: security)?|account|acct|routing|aba|ein|tax id|card|itin)\b[^\d\n$]{0,25})"
    r"(\d[\d \-]{4,}\d)")
_DIGITS = re.compile(r"(?<![\w$.,])\+?\(?\d(?:[ \-.()]{0,2}\d){8,18}(?![\w]|[.,]\d)")
_PHONE = re.compile(r"\+?1?[2-9]\d{2}[2-9]\d{6}")


def _hide_unless_phone(match):
    raw = match.group(0)
    groups = raw.split()
    if len(groups) > 1 and all(re.fullmatch(r"\d{5,7}", g) for g in groups):
        return raw  # monthly sales in a row, like "25000 30000 28000"
    digits = re.sub(r"[^\d+]", "", raw)
    return raw if _PHONE.fullmatch(digits) else HIDDEN


def redact(text):
    """Remove SSNs, EINs, card, routing and account numbers. Phone numbers and dollar amounts stay."""
    text = _LABELLED.sub(lambda m: m.group(1) + HIDDEN, text)
    return _DIGITS.sub(_hide_unless_phone, text)


class RateLimit:
    """At most `count` hits per `seconds` for each key (in memory)."""

    def __init__(self, count, seconds):
        self.count, self.seconds = count, seconds
        self.hits = defaultdict(deque)

    def _recent(self, key):
        now = time.monotonic()
        if len(self.hits) > 5000:
            for k in [k for k, q in self.hits.items() if not q or now - q[-1] > self.seconds]:
                del self.hits[k]
        q = self.hits[key]
        while q and now - q[0] > self.seconds:
            q.popleft()
        return q

    def full(self, key):
        return len(self._recent(key)) >= self.count

    def hit(self, key):
        self._recent(key).append(time.monotonic())
