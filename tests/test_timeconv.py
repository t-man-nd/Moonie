"""Plan §2.6: server time → UTC (NY+7 rule) and display in Vietnam time."""

from datetime import UTC, datetime, timedelta

import pytest

from moonie.timeconv import (
    check_offset,
    expected_server_offset,
    format_vietnam,
    server_epoch_to_utc,
    server_msc_to_utc,
    to_vietnam,
)


def server_epoch(wall: datetime) -> float:
    """Epoch number MT5 would return for a server wall-clock time."""
    return (wall - datetime(1970, 1, 1)).total_seconds()


def test_winter_is_gmt_plus_2() -> None:
    utc = server_epoch_to_utc(server_epoch(datetime(2026, 1, 14, 12, 0)))
    assert utc == datetime(2026, 1, 14, 10, 0, tzinfo=UTC)


def test_summer_is_gmt_plus_3() -> None:
    utc = server_epoch_to_utc(server_epoch(datetime(2026, 7, 15, 12, 0)))
    assert utc == datetime(2026, 7, 15, 9, 0, tzinfo=UTC)


def test_us_dst_week_switches_with_new_york() -> None:
    # US DST starts Sunday 2026-03-08; Europe only on 2026-03-29.
    friday = server_epoch_to_utc(server_epoch(datetime(2026, 3, 6, 12, 0)))
    monday = server_epoch_to_utc(server_epoch(datetime(2026, 3, 9, 12, 0)))
    assert friday == datetime(2026, 3, 6, 10, 0, tzinfo=UTC)
    assert monday == datetime(2026, 3, 9, 9, 0, tzinfo=UTC)
    assert expected_server_offset(datetime(2026, 3, 6, tzinfo=UTC)) == timedelta(hours=2)
    assert expected_server_offset(datetime(2026, 3, 9, tzinfo=UTC)) == timedelta(hours=3)


def test_milliseconds_variant() -> None:
    ms = int(server_epoch(datetime(2026, 1, 14, 12, 0, 0, 250_000)) * 1000)
    assert server_msc_to_utc(ms) == datetime(2026, 1, 14, 10, 0, 0, 250_000, tzinfo=UTC)


def test_offset_check_detects_mismatch() -> None:
    now = datetime(2026, 1, 14, 10, 0, tzinfo=UTC)
    good_tick = int((now + timedelta(hours=2, seconds=-3)).timestamp() * 1000)
    bad_tick = int((now + timedelta(hours=3)).timestamp() * 1000)
    assert check_offset(good_tick, now)
    assert not check_offset(bad_tick, now)


def test_display_in_vietnam_time() -> None:
    utc = datetime(2026, 1, 14, 20, 30, tzinfo=UTC)
    assert to_vietnam(utc).hour == 3  # next day 03:30, UTC+7
    assert format_vietnam(utc) == "2026-01-15 03:30:00 (giờ VN)"
    summer = datetime(2026, 7, 15, 0, 0, tzinfo=UTC)
    assert to_vietnam(summer).utcoffset() == timedelta(hours=7)  # no DST


def test_naive_datetime_rejected_for_display() -> None:
    with pytest.raises(ValueError):
        to_vietnam(datetime(2026, 1, 1))
