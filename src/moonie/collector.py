"""Market data collector (plan §4, T12, T13). Read-only: it never sends orders.

Layout under `~/moonie-data/raw/`:
    bars/broker=XM/symbol=<exact>/tf=<TF>/date=YYYY-MM-DD.parquet   (UTC date)
    ticks/broker=XM/symbol=<exact>/date=YYYY-MM-DD.parquet

Every row keeps the broker's `server_time` next to UTC times, plus `ingest_at`,
`available_at` (null for historical backfill) and `source`.

Rules learned in T12 (plan §7.2):
- `copy_rates_range` refuses ~70 000 bars at once → fetch in chunks.
- An empty range still returns one bar outside the range → filter by time.
- The newest bar may still be forming → keep only bars already closed.
"""

import itertools
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import pyarrow as pa
import pyarrow.parquet as pq

from moonie.timeconv import expected_server_offset, server_epoch_to_utc, server_msc_to_utc

BROKER = "XM"
# MetaTrader5 TIMEFRAME_* values.
TIMEFRAMES: dict[str, tuple[int, timedelta]] = {
    "M15": (15, timedelta(minutes=15)),
    "H4": (16388, timedelta(hours=4)),
}
BAR_CHUNK = {"M15": timedelta(days=120), "H4": timedelta(days=720)}

BAR_SCHEMA = pa.schema(
    [
        ("server_time", pa.int64()),
        ("open_time_utc", pa.timestamp("s", tz="UTC")),
        ("close_time_utc", pa.timestamp("s", tz="UTC")),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("tick_volume", pa.int64()),
        ("spread", pa.int64()),
        ("real_volume", pa.int64()),
        ("ingest_at", pa.timestamp("ms", tz="UTC")),
        ("available_at", pa.timestamp("ms", tz="UTC")),
        ("source", pa.string()),
    ]
)
TICK_SCHEMA = pa.schema(
    [
        ("server_time_msc", pa.int64()),
        ("time_utc", pa.timestamp("ms", tz="UTC")),
        ("bid", pa.float64()),
        ("ask", pa.float64()),
        ("last", pa.float64()),
        ("volume", pa.int64()),
        ("flags", pa.int64()),
        ("volume_real", pa.float64()),
        ("ingest_at", pa.timestamp("ms", tz="UTC")),
        ("available_at", pa.timestamp("ms", tz="UTC")),
        ("source", pa.string()),
    ]
)


class DataSource(Protocol):
    def bars(self, symbol: str, timeframe: int, from_s: int, to_s: int) -> list[dict[str, Any]]: ...

    def ticks(self, symbol: str, from_s: int, to_s: int) -> list[dict[str, Any]]: ...


def to_server_epoch(at_utc: datetime) -> int:
    """UTC instant → MT5 server epoch seconds (NY+7 rule, plan §2.6)."""
    return int((at_utc + expected_server_offset(at_utc)).timestamp())


def bar_dir(root: Path, symbol: str, tf: str) -> Path:
    return root / "raw" / "bars" / f"broker={BROKER}" / f"symbol={symbol}" / f"tf={tf}"


def tick_dir(root: Path, symbol: str) -> Path:
    return root / "raw" / "ticks" / f"broker={BROKER}" / f"symbol={symbol}"


def _chunks(start: datetime, end: datetime, step: timedelta) -> Iterator[tuple[datetime, datetime]]:
    a = start
    while a < end:
        b = min(a + step, end)
        yield a, b
        a = b


@dataclass
class BarFetch:
    rows: list[dict[str, Any]]
    queries: int
    dropped_out_of_range: int
    dropped_unclosed: int


def fetch_bars(
    source: DataSource,
    symbol: str,
    tf: str,
    start: datetime,
    end: datetime,
    *,
    now: datetime,
    source_name: str,
) -> BarFetch:
    """Closed bars with open time in [start, end), deduplicated, sorted."""
    code, length = TIMEFRAMES[tf]
    by_time: dict[int, dict[str, Any]] = {}
    queries = out_of_range = unclosed = 0
    for a, b in _chunks(start, end, BAR_CHUNK[tf]):
        lo, hi = to_server_epoch(a), to_server_epoch(b)
        queries += 1
        for raw in source.bars(symbol, code, lo, hi - 1):
            t = int(raw["time"])
            if not lo <= t < hi:
                out_of_range += 1
                continue
            open_utc = server_epoch_to_utc(t)
            if open_utc + length > now:
                unclosed += 1
                continue
            by_time[t] = {
                "server_time": t,
                "open_time_utc": open_utc,
                "close_time_utc": open_utc + length,
                "open": float(raw["open"]),
                "high": float(raw["high"]),
                "low": float(raw["low"]),
                "close": float(raw["close"]),
                "tick_volume": int(raw["tick_volume"]),
                "spread": int(raw["spread"]),
                "real_volume": int(raw["real_volume"]),
                "ingest_at": now,
                "available_at": None,  # historical backfill (plan §4)
                "source": source_name,
            }
    rows = [by_time[t] for t in sorted(by_time)]
    return BarFetch(rows, queries, out_of_range, unclosed)


def _by_utc_date(rows: Iterable[dict[str, Any]], key: str) -> dict[date, list[dict[str, Any]]]:
    out: dict[date, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(row[key].date(), []).append(row)
    return out


def _write_partition(path: Path, rows: list[dict[str, Any]], schema: pa.Schema, key: str) -> int:
    """Merge with an existing partition, newest ingest wins, sorted by `key`."""
    merged: dict[int, dict[str, Any]] = {}
    if path.exists():
        for row in pq.read_table(path).to_pylist():
            merged[row[key]] = row
    for row in rows:
        merged[row[key]] = row
    table = pa.Table.from_pylist([merged[k] for k in sorted(merged)], schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)
    tmp.replace(path)
    return int(table.num_rows)


def write_bars(root: Path, symbol: str, tf: str, rows: list[dict[str, Any]]) -> int:
    base = bar_dir(root, symbol, tf)
    for day, part in _by_utc_date(rows, "open_time_utc").items():
        _write_partition(base / f"date={day.isoformat()}.parquet", part, BAR_SCHEMA, "server_time")
    return len(rows)


def fetch_ticks(
    source: DataSource,
    symbol: str,
    day: date,
    *,
    now: datetime,
    source_name: str,
) -> list[dict[str, Any]]:
    """Ticks of one UTC day (by `time_msc`), deduplicated on (time_msc, bid, ask)."""
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    end = min(start + timedelta(days=1), now)
    lo, hi = to_server_epoch(start), to_server_epoch(end)
    seen: set[tuple[int, float, float]] = set()
    rows: list[dict[str, Any]] = []
    for raw in source.ticks(symbol, lo, hi):
        msc = int(raw["time_msc"])
        if not lo * 1000 <= msc < hi * 1000:
            continue
        ident = (msc, float(raw["bid"]), float(raw["ask"]))
        if ident in seen:
            continue
        seen.add(ident)
        rows.append(
            {
                "server_time_msc": msc,
                "time_utc": server_msc_to_utc(msc),
                "bid": float(raw["bid"]),
                "ask": float(raw["ask"]),
                "last": float(raw["last"]),
                "volume": int(raw["volume"]),
                "flags": int(raw["flags"]),
                "volume_real": float(raw["volume_real"]),
                "ingest_at": now,
                "available_at": None,
                "source": source_name,
            }
        )
    rows.sort(key=lambda r: (r["server_time_msc"], r["bid"], r["ask"]))
    return rows


def write_ticks(root: Path, symbol: str, day: date, rows: list[dict[str, Any]]) -> Path:
    """One partition per UTC day, written whole (ticks have no unique key)."""
    path = tick_dir(root, symbol) / f"date={day.isoformat()}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    pq.write_table(pa.Table.from_pylist(rows, schema=TICK_SCHEMA), tmp)
    tmp.replace(path)
    return path


def dir_size_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*.parquet")) if path.exists() else 0


# --- coverage (T12) -------------------------------------------------------------------


def read_bars(root: Path, symbol: str, tf: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(bar_dir(root, symbol, tf).glob("date=*.parquet")):
        rows.extend(pq.read_table(path).to_pylist())
    return rows


def _gap_kind(start: datetime, end: datetime) -> str:
    """Name a hole in the bar stream (UTC times of the last bar and the next one)."""
    if start.weekday() == 4 and end.weekday() in (6, 0) and end - start < timedelta(days=4):
        return "weekend"
    if end - start <= timedelta(hours=3):
        return "intraday"
    return "holiday_or_outage"


def bar_coverage(rows: list[dict[str, Any]], tf: str) -> dict[str, Any]:
    _, length = TIMEFRAMES[tf]
    if not rows:
        return {"tf": tf, "bars": 0}
    times = [r["open_time_utc"] for r in rows]
    server_times = [r["server_time"] for r in rows]
    gaps: dict[str, int] = {}
    intraday_start_hours: dict[int, int] = {}
    longest: list[tuple[timedelta, str, str]] = []
    for prev, cur in itertools.pairwise(times):
        hole = cur - prev
        if hole <= length:
            continue
        kind = _gap_kind(prev, cur)
        gaps[kind] = gaps.get(kind, 0) + 1
        if kind == "intraday":
            hour = (prev + length).hour
            intraday_start_hours[hour] = intraday_start_hours.get(hour, 0) + 1
        if kind == "holiday_or_outage":
            longest.append((hole, prev.isoformat(), cur.isoformat()))
    longest.sort(reverse=True)
    bad_ohlc = sum(
        1
        for r in rows
        if not (r["low"] <= min(r["open"], r["close"]) <= max(r["open"], r["close"]) <= r["high"])
    )
    return {
        "tf": tf,
        "bars": len(rows),
        "first_utc": times[0].isoformat(),
        "last_utc": times[-1].isoformat(),
        "duplicates": len(server_times) - len(set(server_times)),
        "unsorted": sum(1 for a, b in itertools.pairwise(times) if b <= a),
        # Bars sit on the server-time grid (server midnight is 21:00/22:00 UTC).
        "off_grid": sum(1 for t in server_times if t % int(length.total_seconds()) != 0),
        "bars_per_year": dict(sorted(Counter(t.year for t in times).items())),
        "bad_ohlc": bad_ohlc,
        "zero_tick_volume": sum(1 for r in rows if r["tick_volume"] == 0),
        "gaps_by_kind": gaps,
        "intraday_gap_start_hour_utc": dict(sorted(intraday_start_hours.items())),
        "longest_other_gaps": [
            {"hours": round(h.total_seconds() / 3600, 1), "after": a, "before": b}
            for h, a, b in longest[:10]
        ],
    }


def tick_coverage(root: Path, symbol: str) -> dict[str, Any]:
    days = []
    for path in sorted(tick_dir(root, symbol).glob("date=*.parquet")):
        table = pq.read_table(path, columns=["server_time_msc", "bid", "ask"])
        msc = table.column("server_time_msc").to_pylist()
        bids = table.column("bid").to_pylist()
        asks = table.column("ask").to_pylist()
        gaps = [b - a for a, b in itertools.pairwise(msc)]
        days.append(
            {
                "date": path.stem.removeprefix("date="),
                "ticks": len(msc),
                "bytes": path.stat().st_size,
                "max_gap_s": round(max(gaps) / 1000, 1) if gaps else None,
                "gaps_over_60s": sum(1 for g in gaps if g > 60_000),
                "crossed_or_zero": sum(
                    1 for b, a in zip(bids, asks, strict=True) if b <= 0 or a < b
                ),
                "unsorted": sum(1 for g in gaps if g < 0),
            }
        )
    return {"days": days, "total_ticks": sum(d["ticks"] for d in days)}


# --- replay check (T13) ---------------------------------------------------------------

COMPARED = ("server_time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume")


def verify_bars(
    root: Path,
    source: DataSource,
    symbol: str,
    tf: str,
    days: list[date],
    *,
    now: datetime,
) -> dict[str, Any]:
    """Re-read stored partitions and compare with a fresh broker query (T13)."""
    checked = mismatched = missing = extra = 0
    examples: list[str] = []
    for day in days:
        path = bar_dir(root, symbol, tf) / f"date={day.isoformat()}.parquet"
        stored = {r["server_time"]: r for r in pq.read_table(path).to_pylist()}
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        fresh = fetch_bars(
            source, symbol, tf, start, start + timedelta(days=1), now=now, source_name=""
        ).rows
        fresh_by_t = {r["server_time"]: r for r in fresh}
        missing += len(fresh_by_t.keys() - stored.keys())
        extra += len(stored.keys() - fresh_by_t.keys())
        for t in stored.keys() & fresh_by_t.keys():
            checked += 1
            a, b = stored[t], fresh_by_t[t]
            ok = all(a[c] == b[c] for c in COMPARED) and a["open_time_utc"] == b["open_time_utc"]
            if not ok:
                mismatched += 1
                if len(examples) < 5:
                    examples.append(f"{tf} {a['open_time_utc']}: stored {a} != fresh {b}")
    return {
        "tf": tf,
        "days": len(days),
        "bars_compared": checked,
        "mismatched": mismatched,
        "missing_in_store": missing,
        "extra_in_store": extra,
        "examples": examples,
    }
