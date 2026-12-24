"""Worker-side checks (B5, C2, B9 second layer), shared with the Wine worker."""

from moonie.worker_rules import (
    QuoteLimits,
    account_reason,
    lot_reason,
    owner_reason,
    quote_reason,
)

OFFSET_MS = 2 * 3_600_000  # server = UTC+2
LIMITS = QuoteLimits(max_quote_age_ms=10_000, max_spread_points=50, server_offset_ms=OFFSET_MS)
NOW_UTC_MS = 1_768_384_800_000


def quote(age_ms: int, bid: float = 4000.0, ask: float = 4000.2) -> str | None:
    return quote_reason(
        tick_time_server_ms=NOW_UTC_MS + OFFSET_MS - age_ms,
        bid=bid,
        ask=ask,
        point=0.01,
        now_utc_ms=NOW_UTC_MS,
        limits=LIMITS,
    )


def test_fresh_quote_passes() -> None:
    assert quote(age_ms=500) is None


def test_stale_quote_blocked() -> None:
    assert quote(age_ms=10_001) == "QUOTE_STALE"


def test_wide_spread_blocked() -> None:
    assert quote(age_ms=0, ask=4000.6) == "SPREAD_TOO_WIDE"


def test_broken_quote_blocked() -> None:
    assert quote(age_ms=0, bid=4001.0, ask=4000.0) == "QUOTE_STALE"


def test_lot_owner_account() -> None:
    assert lot_reason(0.02, 0.01) == "LOT_ABOVE_CAP"
    assert lot_reason(0.01, 0.01) is None
    assert owner_reason(0, 26120001) == "NOT_OWNER"
    assert account_reason(1, "A", 1, "B") == "ACCOUNT_MISMATCH"
