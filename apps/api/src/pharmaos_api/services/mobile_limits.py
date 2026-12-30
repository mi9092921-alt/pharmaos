"""Per-route limits for the mobile surface (plan §5.7, G7).

In-memory sliding windows: the API is a single process on the pharmacy's own
machine, so a shared store would add a dependency for no benefit. Keys are
hashed before they are kept — a username, a thumbprint or a token never sits in
this table in the clear.

What the bucket is keyed on matters as much as the limit. Everything here keys on
the socket peer (`request.client.host`) and never on `X-Forwarded-For`: uvicorn
trusts that header from loopback, and the gateway rewrites it for everything it
proxies, so honouring it in the app would let a forged header move a caller into
someone else's bucket. The gateway-side check is a separate gate (G2).
"""

from __future__ import annotations

import hashlib
import time
from collections import deque
from dataclasses import dataclass

from fastapi import Request

from pharmaos_api.errors import ApiError, ErrorCode
from pharmaos_api.security.client_identity import client_address

_MAX_KEYS = 20_000


@dataclass(frozen=True)
class Rule:
    limit: int
    window: int
    code: str = ErrorCode.RATE_LIMITED
    message: str = "Too many requests."


RULES: dict[str, Rule] = {
    # login: 5 failures / 15 min per account, 10 / min per IP
    "login_ip": Rule(10, 60),
    "login_account_fail": Rule(5, 900, message="Too many failed sign-ins for this account."),
    # nonce: 20 / min per IP, 10 / min per key thumbprint
    "nonce_ip": Rule(20, 60),
    "nonce_thumb": Rule(10, 60),
    # pairing
    "pair_complete_ip": Rule(20, 60),
    "pair_status_token": Rule(30, 60),
    "logout_thumb": Rule(10, 60),
    # re-approval after a restore
    "reapprove_thumb": Rule(10, 60),
    "reapprove_code": Rule(5, 600),  # failures per issued code, for its whole TTL
    # sessions
    "refresh_token": Rule(30, 60),
    "read_session": Rule(60, 60),
    "barcode_session": Rule(60, 60),
}

# "N attempts per code, then the code is burnt" is a count, not a rate.
CODE_ATTEMPTS = {"pair_code": 5, "reapprove_code": 5}


class SlidingWindow:
    def __init__(self, max_keys: int = _MAX_KEYS) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def _bucket(self, key: str, window: int, now: float) -> deque[float]:
        if len(self._hits) > self._max_keys:
            self._prune(now)
        bucket = self._hits.setdefault(key, deque())
        while bucket and now - bucket[0] > window:
            bucket.popleft()
        return bucket

    def _prune(self, now: float) -> None:
        """Keep the table bounded under a flood of DISTINCT keys.

        Buckets are only pruned when their own key is touched again, so an
        unauthenticated caller sending a fresh token/thumbprint per request used to
        grow this dict without limit (the old cap only removed ALREADY-empty
        buckets, of which there are none mid-flood). Drop buckets whose newest hit
        is older than the widest window — they can no longer affect any decision —
        and if distinct keys still outpace ageing out, reset: a momentary loss of
        counters is cheaper than the device running out of memory.
        """
        widest = max(rule.window for rule in RULES.values())
        for stale_key in [k for k, v in self._hits.items() if not v or now - v[-1] > widest]:
            self._hits.pop(stale_key, None)
        if len(self._hits) > self._max_keys:
            self._hits.clear()

    def count(self, scope: str, key: str, now: float | None = None) -> int:
        rule = RULES.get(scope)
        window = rule.window if rule else 60
        moment = now if now is not None else time.monotonic()
        return len(self._bucket(f"{scope}:{key}", window, moment))

    def hit(self, scope: str, key: str, now: float | None = None) -> int:
        moment = now if now is not None else time.monotonic()
        rule = RULES.get(scope)
        window = rule.window if rule else 60
        bucket = self._bucket(f"{scope}:{key}", window, moment)
        bucket.append(moment)
        return len(bucket)

    def clear(self) -> None:
        self._hits.clear()


limiter = SlidingWindow()


def bucket(*parts: str) -> str:
    """A key that is never the raw value: usernames and tokens stay out of memory."""
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return digest[:32]


def client_ip(request: Request) -> str:
    """The real client address: the socket peer, or the address the till
    gateway vouched for (loopback peer plus the gateway secret).

    Never `X-Forwarded-For` (see the module docstring). The trust decision lives
    in `security.client_identity`, so every limiter and every audit row agrees
    on who the caller is.
    """
    return client_address(request)


def enforce(scope: str, key: str) -> None:
    """Check and consume one allowance. Raises 429 when the window is full.

    Consuming here (rather than in the handler) is what makes the limit real: a
    check that never records anything is a limit that never trips.
    """
    rule = RULES[scope]
    if limiter.count(scope, key) >= rule.limit:
        raise ApiError(rule.code, 429, rule.message)
    limiter.hit(scope, key)


def enforce_peek(scope: str, key: str) -> None:
    """Check without consuming — for windows that count failures, not attempts."""
    rule = RULES[scope]
    if limiter.count(scope, key) >= rule.limit:
        raise ApiError(rule.code, 429, rule.message)


def record(scope: str, key: str) -> None:
    limiter.hit(scope, key)


def code_attempts(scope: str, key: str) -> int:
    """How many times this code has been tried (used to burn it)."""
    return limiter.hit(scope, key)


def code_is_burnt(scope: str, key: str) -> bool:
    return limiter.count(scope, key) >= CODE_ATTEMPTS[scope]
