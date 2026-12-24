"""Server time ↔ UTC ↔ Vietnam time (plan §2.6).

Assumption (TBD/POC, checked by `check_offset`): XM server time is
GMT+2 in winter and GMT+3 in summer, switching with the US calendar.
That is always New York wall time + 7 hours, so the conversion needs no
hand-maintained DST table.

MT5 returns times as "server epoch" numbers: seconds (or ms) counted as if
the server wall clock were UTC. Data is stored in UTC; only display uses
Vietnam time.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
SERVER_MINUS_NEW_YORK = timedelta(hours=7)
_EPOCH_NAIVE = datetime(1970, 1, 1)


def server_epoch_to_utc(server_epoch_s: float) -> datetime:
    """Convert an MT5 server epoch (seconds) to an aware UTC datetime.

    The New York wall time on DST-change nights falls on Sunday morning,
    when GOLD is closed, so the ambiguous hour does not occur in practice.
    """
    server_wall = _EPOCH_NAIVE + timedelta(seconds=server_epoch_s)
    new_york_wall = server_wall - SERVER_MINUS_NEW_YORK
    return new_york_wall.replace(tzinfo=NEW_YORK).astimezone(UTC)


def server_msc_to_utc(server_epoch_ms: int) -> datetime:
    """Same as `server_epoch_to_utc` for MT5 `time_msc` values (milliseconds)."""
    return server_epoch_to_utc(server_epoch_ms / 1000)


def expected_server_offset(at_utc: datetime) -> timedelta:
    """Server UTC offset expected at a given instant under the NY+7 rule."""
    new_york_offset = at_utc.astimezone(NEW_YORK).utcoffset()
    if new_york_offset is None:  # pragma: no cover - zoneinfo always returns one
        raise ValueError("New York offset unavailable")
    return new_york_offset + SERVER_MINUS_NEW_YORK


def measure_server_offset(latest_tick_server_ms: int, now_utc: datetime) -> timedelta:
    """Offset measured from a fresh tick, rounded to the whole hour.

    Only meaningful when the market is open and the tick is recent.
    """
    now_utc_ms = int(now_utc.timestamp() * 1000)
    hours = round((latest_tick_server_ms - now_utc_ms) / 3_600_000)
    return timedelta(hours=hours)


def check_offset(latest_tick_server_ms: int, now_utc: datetime) -> bool:
    """True when the measured offset equals the NY+7 rule."""
    return measure_server_offset(latest_tick_server_ms, now_utc) == expected_server_offset(now_utc)


def to_vietnam(at_utc: datetime) -> datetime:
    """Display time for the Host (UTC+7, no DST)."""
    if at_utc.tzinfo is None:
        raise ValueError("naive datetime: pass an aware UTC datetime")
    return at_utc.astimezone(VIETNAM)


def format_vietnam(at_utc: datetime) -> str:
    return to_vietnam(at_utc).strftime("%Y-%m-%d %H:%M:%S (giờ VN)")
