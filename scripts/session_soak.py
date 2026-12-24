"""T16 session soak (docs/proposal/t16_session_soak.md, Host approved 2026-12-24).

Host trades 19:00-23:00 Vietnam time and holds nothing overnight. For each date:

  18:45 VN  start terminal + worker (DISPLAY=:99) and the Gateway (profile poc_lifecycle);
            wait for reconcile, time offset OK; stop off only if reconcile is clean
  19:00     one far BUY LIMIT 0.01 (option P: never fills, no margin)
  19:00-23:00  every minute: worker/Gateway health, tick age; every 5 min CPU/RAM
  23:00     `session-end` (stop on, cancel/close bot orders, check flat), then stop
            Gateway, worker, terminal

Output: ~/moonie-data/session_soak/<date>.jsonl and <date>_summary.json, plus
sessions.json with every session. Only Demo 1. Run detached:
  setsid nohup .venv/bin/python scripts/session_soak.py \
      --dates 2026-12-24,2026-12-26,2026-12-29 > ~/moonie-data/session_soak/runner.out 2>&1 &
Quick check now (start at once, N minutes of session): --now --minutes 5
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import soak

from moonie import bench
from moonie.timeconv import expected_server_offset

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "configs" / "accounts.yaml"
OUT = Path.home() / "moonie-data" / "session_soak"
GATEWAY = "http://127.0.0.1:18800"
WORKER = "http://127.0.0.1:18801"
SYMBOL = "GOLD"
MAGIC = 26120001
VN = timedelta(hours=7)
H = soak.H
TERMINAL_PATTERN = r"^C:\\MT5\\demo1\\terminal64\.exe /portable"
WORKER_PATTERN = r"moonie\.mt5_worker --terminal C:.MT5.demo1"
GROUPS: dict[str, tuple[str, ...]] = {
    "terminal": ("C:\\MT5\\demo1\\terminal64.exe /portable",),
    "worker": ("moonie.mt5_worker --terminal C:\\MT5\\demo1",),
    "gateway": ("moonie gateway serve",),
}

# Pass thresholds (proposal §3.2).
READY_MAX_S = 120
STALE_TICK_S = 10
STALE_MAX_MINUTES = 3
RSS_MAX_MIB = 3 * 1024


def vn_time(day: date, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=UTC) - VN


def log(msg: str) -> None:
    print(f"{datetime.now(UTC).isoformat(timespec='seconds')} {msg}", flush=True)


def sleep_until(t: datetime) -> None:
    while (left := (t - datetime.now(UTC)).total_seconds()) > 0:
        time.sleep(min(left, 60))


# --- processes -------------------------------------------------------------------------


def config_variant() -> Path:
    data = yaml.safe_load(CONFIG.read_text())
    for acc in data["accounts"]:
        if acc["account_ref"] == "demo1":
            acc["risk_profile"] = "poc_lifecycle"
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "config.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True))
    path.chmod(0o600)
    return path


def ensure_xvfb() -> None:
    if Path("/tmp/.X11-unix/X99").exists():
        return
    subprocess.run(["docker", "start", "moonie-xvfb"], check=True, capture_output=True)
    for _ in range(30):
        if Path("/tmp/.X11-unix/X99").exists():
            return
        time.sleep(1)
    raise RuntimeError("Xvfb :99 did not start")


def spawn(argv: list[str], logname: str, env: dict[str, str]) -> subprocess.Popen[bytes]:
    out = open(OUT / logname, "ab")  # noqa: SIM115 - lives with the process
    return subprocess.Popen(
        argv, cwd=REPO, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
    )


def wait_for(fn: Any, timeout_s: float, every_s: float = 2.0) -> Any:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            got = fn()
            if got:
                return got
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        time.sleep(every_s)
    return None


def get(url: str) -> Any:
    r = httpx.get(url, headers=H, timeout=30)
    r.raise_for_status()
    return r.json()


def post(path: str, body: dict[str, Any] | None = None) -> Any:
    r = httpx.post(f"{GATEWAY}{path}", headers=H, json=body, timeout=120)
    return r.json()


def items() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    snap = get(f"{WORKER}/snapshot")
    return snap["orders"], snap["positions"]


def host_tickets() -> list[int]:
    orders, positions = items()
    return sorted(x["ticket"] for x in [*orders, *positions] if x["magic"] != MAGIC)


def bot_tickets() -> list[int]:
    orders, positions = items()
    return sorted(x["ticket"] for x in [*orders, *positions] if x["magic"] == MAGIC)


def stop_all(
    gateway: subprocess.Popen[bytes] | None, worker: subprocess.Popen[bytes] | None
) -> None:
    """Stop only what this runner started: Gateway, worker, Demo 1 terminal."""
    for proc in (gateway, worker):
        if proc is not None and proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
    subprocess.run(["pkill", "-TERM", "-f", WORKER_PATTERN], check=False)
    subprocess.run(["pkill", "-TERM", "-f", TERMINAL_PATTERN], check=False)
    for _ in range(20):
        if subprocess.run(["pgrep", "-f", TERMINAL_PATTERN], capture_output=True).returncode:
            return
        time.sleep(1)
    subprocess.run(["pkill", "-KILL", "-f", TERMINAL_PATTERN], check=False)


# --- one session -------------------------------------------------------------------------


def far_limit(name: str) -> dict[str, Any]:
    tick = get(f"{WORKER}/tick/{SYMBOL}")
    price = round(float(tick["bid"]) - 150, 2)
    result: dict[str, Any] = post(
        "/submit",
        {
            "account_ref": "demo1",
            "idempotency_key": name,
            "symbol": SYMBOL,
            "side": "BUY",
            "kind": "LIMIT",
            "volume": 0.01,
            "sl": round(price - 2.5, 2),
            "tp": round(price + 4.0, 2),
            "price": price,
        },
    )
    return result


def run_session(label: str, start: datetime, open_at: datetime, end: datetime) -> dict[str, Any]:
    path = OUT / f"{label}.jsonl"
    summary: dict[str, Any] = {"label": label, "start_utc": start.isoformat()}
    config = config_variant()
    env = {**os.environ, "DISPLAY": ":99"}
    gw_proc = wk_proc = None
    sleep_until(start)
    log(f"{label}: starting")
    try:
        ensure_xvfb()
        t0 = time.monotonic()
        moonie = str(REPO / ".venv/bin/moonie")
        wk_proc = spawn(
            [moonie, "worker", "run", "demo1", "--config", str(config)], "worker.out", env
        )
        health = wait_for(lambda: (h := get(f"{WORKER}/health"))["connected"] and h, 300)
        summary["worker_ready_s"] = round(time.monotonic() - t0, 1)
        if not health:
            summary["error"] = "worker not ready in 300 s"
            return summary
        gw_proc = spawn([moonie, "gateway", "serve", "--config", str(config)], "gateway.out", env)
        gh = wait_for(
            lambda: (g := get(f"{GATEWAY}/health/demo1"))["startup_locked"] is False and g, 120
        )
        summary["ready_s"] = round(time.monotonic() - t0, 1)
        if not gh:
            summary["error"] = "gateway still locked after 120 s"
            return summary
        tick = get(f"{WORKER}/tick/{SYMBOL}")
        now = datetime.now(UTC)
        server_now_ms = int((now + expected_server_offset(now)).timestamp() * 1000)
        summary["start_tick_age_s"] = round((server_now_ms - tick["time_msc"]) / 1000, 1)
        if summary["start_tick_age_s"] > 600:
            summary["skipped"] = "MARKET_CLOSED"
            return summary
        summary["startup"] = {
            k: gh.get(k)
            for k in ("time_offset", "trade_allowed", "unknown_intents", "stop_on", "identity_ok")
        }
        summary["host_tickets_start"] = host_tickets()
        leftover = bot_tickets()
        if leftover:  # an earlier run was cut off: close what it left first
            summary["leftover_bot_tickets"] = leftover
            cleanup = post("/session-end/demo1")
            summary["leftover_cleanup"] = {k: cleanup.get(k) for k in ("flat", "reason")}
            log(f"{label}: leftover {leftover} cleaned {summary['leftover_cleanup']}")
            gh = get(f"{GATEWAY}/health/demo1")
        clean = gh.get("unknown_intents") == 0 and not bot_tickets()
        summary["startup_clean"] = clean
        if gh.get("stop_on") and clean:
            post("/stop/demo1", {"on": False})

        sleep_until(open_at)
        run_id = datetime.now(UTC).strftime("%H%M%S")  # a rerun gets a new key
        placed = far_limit(f"session-{label}-pending-{run_id}")
        summary["pending"] = {k: placed.get(k) for k in ("state", "reason", "broker_ticket")}
        log(f"{label}: pending {summary['pending']}")

        n = 0
        with path.open("a") as f:
            while datetime.now(UTC) < end:
                row = soak.sample(WORKER, GATEWAY, SYMBOL)
                if n % 5 == 0:
                    row["resources"] = bench.resources(GROUPS, 5)
                f.write(json.dumps(row, default=str) + "\n")
                f.flush()
                n += 1
                left = (end - datetime.now(UTC)).total_seconds()
                time.sleep(max(0.0, min(left, 60 - (time.time() % 60))))

        t1 = time.monotonic()
        report = post("/session-end/demo1")
        summary["session_end"] = {
            k: report.get(k)
            for k in (
                "flat",
                "reason",
                "remaining_orders",
                "remaining_positions",
                "unknown_intents",
            )
        }
        summary["session_end"]["cancels"] = [c.get("state") for c in report.get("cancels", [])]
        summary["session_end"]["closes"] = [c.get("state") for c in report.get("closes", [])]
        summary["session_end_s"] = round(time.monotonic() - t1, 1)
        summary["bot_tickets_end"] = bot_tickets()
        summary["host_tickets_end"] = host_tickets()
        log(f"{label}: session end {summary['session_end']}")
    except Exception as exc:  # recorded; shutdown still runs
        summary["error"] = f"{type(exc).__name__}: {exc}"[:300]
        log(f"{label}: error {summary['error']}")
    finally:
        t2 = time.monotonic()
        stop_all(gw_proc, wk_proc)
        summary["shutdown_s"] = round(time.monotonic() - t2, 1)
        if path.exists():
            summary.update(evaluate(path, open_at))
        summary["pass"] = passed(summary)
        (OUT / f"{label}_summary.json").write_text(json.dumps(summary, indent=2, default=str))
        log(f"{label}: done pass={summary['pass']}")
    return summary


def _longest_run(flags: list[bool]) -> int:
    best = cur = 0
    for flag in flags:
        cur = cur + 1 if flag else 0
        best = max(best, cur)
    return best


def evaluate(path: Path, open_at: datetime) -> dict[str, Any]:
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    trading = [r for r in rows if datetime.fromisoformat(r["t"]) >= open_at]
    down = ["worker_error" in r or r.get("worker", {}).get("connected") is False for r in trading]
    stale = [(r.get("tick_age_s") or 0) > STALE_TICK_S for r in trading]
    rss = [r["resources"]["total_rss_mib"] for r in rows if "resources" in r]
    lat = [r["worker_ms"] for r in rows if "worker_ms" in r]
    return {
        "samples": len(rows),
        "worker_errors": sum(1 for r in rows if "worker_error" in r),
        "gateway_errors": sum(1 for r in rows if "gateway_error" in r),
        "trade_disabled": sum(1 for r in rows if r.get("worker", {}).get("trade_allowed") is False),
        "offset_mismatch": sum(
            1 for r in rows if r.get("gateway", {}).get("time_offset") == "MISMATCH"
        ),
        "longest_down_min": _longest_run(down),
        "longest_stale_min": _longest_run(stale),
        "rss_max_mib": max(rss) if rss else None,
        "worker_ms": bench.percentiles(lat) if lat else None,
    }


def passed(s: dict[str, Any]) -> bool | None:
    if s.get("skipped"):
        return None
    end = s.get("session_end") or {}
    return bool(
        "error" not in s
        and s.get("ready_s", 1e9) <= READY_MAX_S
        and s.get("startup_clean")
        and (s.get("startup") or {}).get("time_offset") == "OK"
        and (s.get("pending") or {}).get("state") == "ACCEPTED"
        and s.get("longest_down_min", 99) <= 1  # one missed minute = recovered < 60 s
        and s.get("longest_stale_min", 99) <= STALE_MAX_MINUTES
        and s.get("gateway_errors", 1) == 0
        and s.get("trade_disabled", 1) == 0
        and s.get("offset_mismatch", 1) == 0
        and (s.get("rss_max_mib") or 0) < RSS_MAX_MIB
        and end.get("flat") is True
        and s.get("bot_tickets_end") == []
        and s.get("host_tickets_start") == s.get("host_tickets_end")
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dates", default="", help="comma list of YYYY-MM-DD (Vietnam dates)")
    parser.add_argument("--start", default="18:45")
    parser.add_argument("--open", default="19:00")
    parser.add_argument("--end", default="23:00")
    parser.add_argument("--now", action="store_true", help="one session starting now")
    parser.add_argument("--minutes", type=float, default=5, help="session length with --now")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "runner.pid").write_text(str(os.getpid()))
    plan: list[tuple[str, datetime, datetime, datetime]] = []
    if args.now:
        now = datetime.now(UTC)
        plan.append(
            (
                "check-" + now.strftime("%Y%m%dT%H%MZ"),
                now,
                now,
                now + timedelta(minutes=args.minutes),
            )
        )
    for d in filter(None, args.dates.split(",")):
        day = date.fromisoformat(d)
        plan.append(
            (
                day.isoformat(),
                vn_time(day, args.start),
                vn_time(day, args.open),
                vn_time(day, args.end),
            )
        )
    sessions_path = OUT / "sessions.json"
    done: list[dict[str, Any]] = (
        json.loads(sessions_path.read_text()) if sessions_path.exists() else []
    )
    for label, start, open_at, end in plan:
        if end <= datetime.now(UTC):
            log(f"{label}: already past, skipped")
            continue
        done.append(run_session(label, start, open_at, end))
        sessions_path.write_text(json.dumps(done, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
