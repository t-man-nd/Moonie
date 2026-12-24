"""Collector with a fake data source (fixture results; real numbers come from Demo runs).

Covers the T12 lessons: chunked queries, the out-of-range bar MT5 returns for
an empty range, the still-forming newest bar, duplicates, partitions by UTC
date, coverage gaps, and the T13 replay comparison.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from moonie import collector
from moonie.bench import percentiles
from moonie.collector import to_server_epoch

M15 = timedelta(minutes=15)
NOW = datetime(2026, 12, 21, 12, 7, tzinfo=UTC)  # Monday


class FakeSource:
    """Serves M15 bars from a fixed UTC list; mimics MT5's range quirks."""

    def __init__(self, opens_utc: list[datetime]) -> None:
        self.server_times = sorted({to_server_epoch(t) for t in opens_utc})
        self.queries: list[tuple[int, int]] = []
        self.price_shift = 0.0

    def bar(self, t: int) -> dict[str, Any]:
        p = 4000.0 + (t % 7) + self.price_shift
        return {
            "time": t,
            "open": p,
            "high": p + 2,
            "low": p - 2,
            "close": p + 1,
            "tick_volume": 10,
            "spread": 50,
            "real_volume": 0,
        }

    def bars(self, symbol: str, timeframe: int, from_s: int, to_s: int) -> list[dict[str, Any]]:
        self.queries.append((from_s, to_s))
        inside = [t for t in self.server_times if from_s <= t <= to_s]
        if not inside:  # MT5 quirk seen in T12: one bar from outside the range
            before = [t for t in self.server_times if t < from_s]
            inside = before[-1:]
        rows = [self.bar(t) for t in inside]
        return rows + rows[:1]  # and a duplicate

    def ticks(self, symbol: str, from_s: int, to_s: int) -> list[dict[str, Any]]:
        out = []
        for i in range(0, (to_s - from_s), 600):
            msc = (from_s + i) * 1000
            out.append(
                {
                    "time_msc": msc,
                    "bid": 4000.0,
                    "ask": 4000.5,
                    "last": 0.0,
                    "volume": 0,
                    "flags": 6,
                    "volume_real": 0.0,
                }
            )
        return out + out[:1]


def m15_week() -> list[datetime]:
    """Thu 2026-12-17 00:00 → Mon 2026-12-21 12:00 UTC, weekend closed, daily break 22:00."""
    t = datetime(2026, 12, 17, tzinfo=UTC)
    out = []
    while t < datetime(2026, 12, 21, 12, 15, tzinfo=UTC):
        weekend = (t.weekday() == 4 and t.hour >= 22) or t.weekday() == 5
        weekend = weekend or (t.weekday() == 6 and t.hour < 23)
        if not weekend and t.hour != 22:
            out.append(t)
        t += M15
    return out


def test_fetch_filters_range_unclosed_and_duplicates() -> None:
    source = FakeSource(m15_week())
    start, end = datetime(2026, 12, 18, tzinfo=UTC), NOW
    got = collector.fetch_bars(source, "GOLD", "M15", start, end, now=NOW, source_name="t")
    times = [r["open_time_utc"] for r in got.rows]
    assert times == sorted(set(times))
    assert times[0] >= start and all(t + M15 <= NOW for t in times)
    assert got.dropped_unclosed == 1  # 12:00 bar closes at 12:15 > NOW
    assert all(r["available_at"] is None and r["source"] == "t" for r in got.rows)


def test_empty_range_quirk_is_filtered() -> None:
    source = FakeSource(m15_week())
    sat = datetime(2026, 12, 19, 6, tzinfo=UTC)
    got = collector.fetch_bars(
        source, "GOLD", "M15", sat, sat + timedelta(hours=2), now=NOW, source_name="t"
    )
    assert got.rows == [] and got.dropped_out_of_range == 2  # the bar + its duplicate


def test_long_ranges_are_chunked() -> None:
    source = FakeSource(m15_week())
    start = datetime(2025, 1, 1, tzinfo=UTC)
    collector.fetch_bars(source, "GOLD", "M15", start, NOW, now=NOW, source_name="t")
    assert len(source.queries) == 6  # ~720 days / 120-day chunks
    spans = [b - a for a, b in source.queries]
    assert max(spans) < 121 * 86_400


def test_partitions_merge_and_coverage(tmp_path: Path) -> None:
    source = FakeSource(m15_week())
    start = datetime(2026, 12, 17, tzinfo=UTC)
    rows = collector.fetch_bars(source, "GOLD", "M15", start, NOW, now=NOW, source_name="t").rows
    collector.write_bars(tmp_path, "GOLD", "M15", rows)
    collector.write_bars(tmp_path, "GOLD", "M15", rows[-10:])  # re-ingest overlaps
    base = collector.bar_dir(tmp_path, "GOLD", "M15")
    assert base.parts[-4:] == ("bars", "broker=XM", "symbol=GOLD", "tf=M15")
    assert sorted(p.stem for p in base.glob("*.parquet"))[0] == "date=2026-12-17"
    stored = collector.read_bars(tmp_path, "GOLD", "M15")
    cov = collector.bar_coverage(stored, "M15")
    assert cov["bars"] == len(rows) and cov["duplicates"] == 0 and cov["unsorted"] == 0
    assert cov["off_grid"] == 0 and cov["bad_ohlc"] == 0
    assert cov["gaps_by_kind"] == {"intraday": 1, "weekend": 1}  # Thu break, Fri→Sun
    assert cov["intraday_gap_start_hour_utc"] == {22: 1}


def test_ticks_partition_by_utc_day(tmp_path: Path) -> None:
    source = FakeSource([])
    day = date(2026, 12, 18)
    rows = collector.fetch_ticks(source, "GOLD", day, now=NOW, source_name="t")
    assert len(rows) == 144  # every 10 min, duplicate removed
    assert all(r["time_utc"].date() == day for r in rows)
    collector.write_ticks(tmp_path, "GOLD", day, rows)
    cov = collector.tick_coverage(tmp_path, "GOLD")
    assert cov["total_ticks"] == 144 and cov["days"][0]["gaps_over_60s"] == 143


def test_replay_check_matches_then_detects_change(tmp_path: Path) -> None:
    source = FakeSource(m15_week())
    start = datetime(2026, 12, 17, tzinfo=UTC)
    rows = collector.fetch_bars(source, "GOLD", "M15", start, NOW, now=NOW, source_name="t").rows
    collector.write_bars(tmp_path, "GOLD", "M15", rows)
    days = [date(2026, 12, 17), date(2026, 12, 18)]
    ok = collector.verify_bars(tmp_path, source, "GOLD", "M15", days, now=NOW)
    assert ok["bars_compared"] > 100 and ok["mismatched"] == 0 and ok["missing_in_store"] == 0
    source.price_shift = 0.5
    bad = collector.verify_bars(tmp_path, source, "GOLD", "M15", days, now=NOW)
    assert bad["mismatched"] == bad["bars_compared"]


def test_percentiles() -> None:
    p = percentiles([float(x) for x in range(1, 101)])
    assert (p["p50"], p["p95"], p["p99"], p["max"]) == (51.0, 96.0, 100.0, 100.0)
