"""T16 soak (plan §6): read-only, runs for --hours (default 72). No orders.

Every minute: worker health + tick age, Gateway health.
Every 5 minutes: CPU/RAM of terminal, worker, Gateway.
Every 30 minutes: incremental M15 collect of the last 2 days (Parquet).
Samples go to ~/moonie-data/soak/<start>.jsonl; a summary is written at the end
and every hour to ~/moonie-data/soak/<start>_summary.json.

Run detached (survives the shell):
  setsid nohup .venv/bin/python scripts/soak.py --hours 72 > ~/moonie-data/soak/soak.out 2>&1 &
Stop: kill the pid in ~/moonie-data/soak/soak.pid
"""

import argparse
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from moonie import bench, collector
from moonie.http_worker import HttpWorker
from moonie.timeconv import expected_server_offset

DATA = Path.home() / "moonie-data"
TOKEN = (Path.home() / ".config/moonie/gateway.token").read_text().strip()
H = {"Authorization": f"Bearer {TOKEN}"}


def sample(worker_url: str, gateway_url: str, symbol: str) -> dict[str, Any]:
    now = datetime.now(UTC)
    row: dict[str, Any] = {"t": now.isoformat()}
    t0 = time.perf_counter()
    try:
        h = httpx.get(f"{worker_url}/health", headers=H, timeout=30).json()
        row["worker"] = h
        row["worker_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        tick = httpx.get(f"{worker_url}/tick/{symbol}", headers=H, timeout=30).json()
        server_now_ms = int((now + expected_server_offset(now)).timestamp() * 1000)
        row["tick_age_s"] = round((server_now_ms - tick["time_msc"]) / 1000, 1)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        row["worker_error"] = f"{type(exc).__name__}: {exc}"[:200]
    try:
        g = httpx.get(f"{gateway_url}/health/demo1", headers=H, timeout=30).json()
        row["gateway"] = {
            k: g.get(k)
            for k in ("worker", "startup_locked", "time_offset", "trade_allowed", "unknown_intents")
        }
    except (httpx.HTTPError, ValueError) as exc:
        row["gateway_error"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def summarize(path: Path, start: datetime) -> dict[str, Any]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    health = [r for r in rows if "worker" in r or "worker_error" in r]
    res = [r["resources"] for r in rows if "resources" in r]
    collects = [r["collect"] for r in rows if "collect" in r]
    rss = [r["total_rss_mib"] for r in res]
    lat = [r["worker_ms"] for r in health if "worker_ms" in r]
    return {
        "start_utc": start.isoformat(),
        "last_utc": rows[-1]["t"] if rows else None,
        "hours": round((datetime.now(UTC) - start).total_seconds() / 3600, 2),
        "health_samples": len(health),
        "worker_errors": sum(1 for r in health if "worker_error" in r),
        "worker_disconnected": sum(
            1 for r in health if r.get("worker", {}).get("connected") is False
        ),
        "trade_disabled_samples": sum(
            1 for r in health if r.get("worker", {}).get("trade_allowed") is False
        ),
        "gateway_errors": sum(1 for r in health if "gateway_error" in r),
        "gateway_locked_samples": sum(
            1 for r in health if r.get("gateway", {}).get("startup_locked")
        ),
        "offset_mismatch_samples": sum(
            1 for r in health if r.get("gateway", {}).get("time_offset") == "MISMATCH"
        ),
        "worker_ms": bench.percentiles(lat) if lat else None,
        "rss_mib": {"first": rss[0], "max": max(rss), "last": rss[-1]} if rss else None,
        "collect_runs": len(collects),
        "collect_errors": sum(1 for c in collects if "error" in c),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=72)
    parser.add_argument("--worker", default="http://127.0.0.1:18801")
    parser.add_argument("--gateway", default="http://127.0.0.1:18800")
    parser.add_argument("--symbol", default="GOLD")
    args = parser.parse_args()

    out_dir = DATA / "soak"
    out_dir.mkdir(parents=True, exist_ok=True)
    start = datetime.now(UTC)
    stamp = start.strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}.jsonl"
    summary_path = out_dir / f"{stamp}_summary.json"
    (out_dir / "soak.pid").write_text(str(os.getpid()))
    worker = HttpWorker(args.worker, TOKEN, timeout_s=120)
    end = start + timedelta(hours=args.hours)
    tick_no = 0
    groups = {
        "terminal": ("C:\\MT5\\demo1\\terminal64.exe /portable",),
        "worker": ("moonie.mt5_worker --terminal C:\\MT5\\demo1",),
        "gateway": ("moonie gateway serve",),
    }
    with path.open("a") as f:
        while datetime.now(UTC) < end:
            row = sample(args.worker, args.gateway, args.symbol)
            if tick_no % 5 == 0:
                row["resources"] = bench.resources(groups, 5)
            if tick_no % 30 == 0:
                now = datetime.now(UTC)
                try:
                    got = collector.fetch_bars(
                        worker,
                        args.symbol,
                        "M15",
                        now - timedelta(days=2),
                        now,
                        now=now,
                        source_name="demo1:soak",
                    )
                    collector.write_bars(DATA, args.symbol, "M15", got.rows)
                    row["collect"] = {"bars": len(got.rows)}
                except Exception as exc:  # recorded, the soak goes on
                    row["collect"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
            f.write(json.dumps(row, default=str) + "\n")
            f.flush()
            if tick_no % 60 == 0:
                summary_path.write_text(json.dumps(summarize(path, start), indent=2))
            tick_no += 1
            time.sleep(max(0.0, 60 - (time.time() % 60)))
    summary_path.write_text(json.dumps(summarize(path, start), indent=2))
    worker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
