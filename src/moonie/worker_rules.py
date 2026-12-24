"""Checks the worker runs right before `order_send` (plan §2.5).

Standard library only: the Windows worker under Wine imports this module
as-is, and the FakeWorker uses the same functions, so unit tests exercise
the real rules.

Quote age uses the server UTC offset that the Gateway sends with each
request, so the worker needs no time-zone database.
"""

from dataclasses import dataclass

REASON_QUOTE_STALE = "QUOTE_STALE"
REASON_SPREAD_TOO_WIDE = "SPREAD_TOO_WIDE"
REASON_LOT_ABOVE_CAP = "LOT_ABOVE_CAP"
REASON_NOT_OWNER = "NOT_OWNER"
REASON_ACCOUNT_MISMATCH = "ACCOUNT_MISMATCH"

_LOT_EPSILON = 1e-9


@dataclass(frozen=True)
class QuoteLimits:
    max_quote_age_ms: int
    max_spread_points: int
    server_offset_ms: int  # server wall clock minus UTC, from the Gateway


def quote_reason(
    *,
    tick_time_server_ms: int,
    bid: float,
    ask: float,
    point: float,
    now_utc_ms: int,
    limits: QuoteLimits,
) -> str | None:
    """Return a reason code if the quote must not be used, else None."""
    server_now_ms = now_utc_ms + limits.server_offset_ms
    age_ms = server_now_ms - tick_time_server_ms
    if age_ms > limits.max_quote_age_ms:
        return REASON_QUOTE_STALE
    if bid <= 0 or ask <= 0 or ask < bid:
        return REASON_QUOTE_STALE
    spread_points = (ask - bid) / point
    if spread_points > limits.max_spread_points + _LOT_EPSILON:
        return REASON_SPREAD_TOO_WIDE
    return None


def lot_reason(volume: float, max_lot: float) -> str | None:
    return REASON_LOT_ABOVE_CAP if volume > max_lot + _LOT_EPSILON else None


def owner_reason(broker_magic: int, expected_magic: int) -> str | None:
    return REASON_NOT_OWNER if broker_magic != expected_magic else None


def account_reason(
    login: int, server: str, expected_login: int, expected_server: str
) -> str | None:
    if login != expected_login or server != expected_server:
        return REASON_ACCOUNT_MISMATCH
    return None
