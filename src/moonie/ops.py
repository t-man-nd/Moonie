"""Operations on the target machine: run a worker under Wine, serve the
Gateway, and the read-only T11 probe. Used by `moonie` CLI subcommands.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from moonie.config import Account, Mode, MoonieConfig
from moonie.gateway import Gateway
from moonie.http_worker import HttpWorker
from moonie.service import DEFAULT_TOKEN_PATH, create_app, read_token
from moonie.store import Store
from moonie.timeconv import expected_server_offset, measure_server_offset
from moonie.worker_api import Side

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = Path("~/moonie-data").expanduser()


def to_windows_path(path: Path) -> str:
    """Wine maps the Linux root to drive Z:."""
    return "Z:" + str(path.resolve()).replace("/", "\\")


def worker_command(account: Account, port: int) -> tuple[list[str], dict[str, str]]:
    """argv + environment to start the mt5_worker of one DEMO account."""
    if account.mode is not Mode.DEMO:
        raise ValueError(f"{account.account_ref}: only DEMO accounts have a broker worker")
    missing = [
        n
        for n in ("terminal_path", "secret_ref", "wine_prefix", "expected_login", "expected_server")
        if getattr(account, n) is None
    ]
    if missing:
        raise ValueError(f"{account.account_ref}: missing {missing}")
    log_file = DATA_ROOT / "logs" / f"worker-{account.account_ref}.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        "wine",
        account.windows_python,
        "-m",
        "moonie.mt5_worker",
        "--terminal",
        str(account.terminal_path),
        "--secret-ref",
        str(account.secret_ref),
        "--repo",
        to_windows_path(REPO_ROOT),
        "--expected-login",
        str(account.expected_login),
        "--expected-server",
        str(account.expected_server),
        "--port",
        str(port),
        "--token-file",
        to_windows_path(DEFAULT_TOKEN_PATH),
        "--log-file",
        to_windows_path(log_file),
    ]
    env = {
        **os.environ,
        "WINEPREFIX": str(Path(str(account.wine_prefix)).expanduser()),
        "WINEDEBUG": "-all",
        "PYTHONPATH": to_windows_path(REPO_ROOT / "src"),
        "PYTHONUTF8": "1",
    }
    return argv, env


def port_of(account: Account) -> int:
    if account.worker_url is None:
        raise ValueError(f"{account.account_ref}: no worker_url")
    from urllib.parse import urlparse

    port = urlparse(account.worker_url).port
    if port is None:
        raise ValueError(f"{account.account_ref}: worker_url needs a port")
    return port


def build_gateway(config: MoonieConfig, token: str) -> tuple[Gateway, dict[str, HttpWorker]]:
    workers = {
        a.account_ref: HttpWorker(a.worker_url, token, timeout_s=config.limits.worker_timeout_s)
        for a in config.accounts
        if a.mode is Mode.DEMO and a.worker_url
    }
    store = Store(Path(config.gateway.state_db).expanduser())
    return Gateway(config, store, workers), workers


def serve(config: MoonieConfig) -> None:
    """Run the Gateway; reconcile each reachable account first (startup lock)."""
    import uvicorn

    token = read_token()
    gateway, workers = build_gateway(config, token)
    for ref in workers:
        try:
            report = gateway.reconcile(ref)
            print(f"{ref}: reconciled, unresolved={report.unresolved}")
        except Exception as exc:  # stays locked; health shows why
            print(f"{ref}: worker not reachable, stays locked ({exc})")
    app = create_app(gateway, token)
    uvicorn.run(app, host=config.gateway.host, port=config.gateway.port, log_level="info")


def probe(account: Account, symbol: str, token: str, timeout_s: float) -> dict[str, Any]:
    """T11 read-only: contract snapshot, margin/profit, time offset. No orders."""
    if account.worker_url is None:
        raise ValueError("no worker")
    worker = HttpWorker(account.worker_url, token, timeout_s=timeout_s)
    try:
        now = datetime.now(UTC)
        raw = worker.symbol_raw(symbol)
        tick = worker.tick(symbol)
        info = worker.account_info()
        health = worker.health()
        price = tick.ask
        result: dict[str, Any] = {
            "measured_at_utc": now.isoformat(),
            "account_ref": account.account_ref,
            "identity_ok": info.login == account.expected_login
            and info.server == account.expected_server,
            "terminal_build": health.terminal_build,
            "trade_allowed": health.trade_allowed,
            "account": {"currency": info.currency, "leverage": info.leverage},
            "symbol": symbol,
            "tick": {"bid": tick.bid, "ask": tick.ask, "time_msc_server": tick.time_msc},
            "spread_points": round((tick.ask - tick.bid) / raw["point"]),
            "time_offset": {
                "measured_h": measure_server_offset(tick.time_msc, now).total_seconds() / 3600,
                "expected_h": expected_server_offset(now).total_seconds() / 3600,
                "tick_age_s": (
                    int((now + expected_server_offset(now)).timestamp() * 1000) - tick.time_msc
                )
                / 1000,
            },
            "margin_0_01": {
                "buy": worker.calc_margin(symbol, Side.BUY, 0.01, tick.ask),
                "sell": worker.calc_margin(symbol, Side.SELL, 0.01, tick.bid),
            },
            "loss_0_01_buy_at_sl_distance_usd": {
                str(d): worker.calc_profit(symbol, Side.BUY, 0.01, price, price - d)
                for d in (1, 5, 10)
            },
            "symbol_info": raw,
        }
    finally:
        worker.close()
    out_dir = DATA_ROOT / "snapshots" / "symbol_info"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}_{account.account_ref}_{symbol}.json"
    path.write_text(json.dumps(result, indent=2, default=str))
    result["saved_to"] = str(path)
    return result


# --- step 3 read-only tools: order_check sample, collector, benchmarks ---------------


def _save_report(kind: str, account_ref: str, data: dict[str, Any]) -> Path:
    out_dir = DATA_ROOT / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}_{account_ref}_{kind}.json"
    path.write_text(json.dumps(data, indent=2, default=str))
    return path


def order_check_sample(
    account: Account, config: MoonieConfig, symbol: str, sl_usd: float, token: str
) -> dict[str, Any]:
    """§5: `order_check` for a 0.01 lot market BUY and a far BUY LIMIT. Sends nothing."""
    from dataclasses import replace

    from moonie.worker_api import Action, OrderKind, OrderRequest

    worker = _worker(account, token, config.limits.worker_timeout_s)
    try:
        tick = worker.tick(symbol)
        now = datetime.now(UTC)
        base = OrderRequest(
            action=Action.OPEN,
            expected_login=int(account.expected_login or 0),
            expected_server=str(account.expected_server),
            magic=account.magic,
            symbol=symbol,
            side=Side.BUY,
            kind=OrderKind.MARKET,
            volume=0.01,
            sl=round(tick.ask - sl_usd, 2),
            tp=round(tick.ask + 1.5 * sl_usd, 2),
            max_lot=account.max_lot_per_order,
            max_quote_age_ms=config.limits.max_quote_age_ms,
            max_spread_points=config.limits.max_spread_points,
            deviation_points=config.limits.deviation_points,
            server_offset_ms=int(expected_server_offset(now).total_seconds() * 1000),
        )
        far = round(tick.bid - 100, 2)
        limit = replace(
            base,
            kind=OrderKind.LIMIT,
            price=far,
            sl=round(far - sl_usd, 2),
            tp=round(far + 1.5 * sl_usd, 2),
        )
        result = {
            "measured_at_utc": now.isoformat(),
            "account_ref": account.account_ref,
            "tick": {"bid": tick.bid, "ask": tick.ask},
            "sl_distance_usd": sl_usd,
            "market_buy_0_01": worker.check(base),
            "buy_limit_0_01_far": worker.check(limit),
            "lot_above_cap_0_02": worker.check(replace(base, volume=0.02)),
        }
    finally:
        worker.close()
    result["saved_to"] = str(_save_report("order_check", account.account_ref, result))
    return result


def _worker(account: Account, token: str, timeout_s: float) -> HttpWorker:
    if account.worker_url is None:
        raise ValueError(f"{account.account_ref}: no worker")
    return HttpWorker(account.worker_url, token, timeout_s=timeout_s)


def collect(
    account: Account,
    symbol: str,
    tfs: list[str],
    start: datetime,
    end: datetime,
    tick_days: int,
    tick_quota_gb: float,
    token: str,
) -> dict[str, Any]:
    """Backfill bars (and the last `tick_days` UTC days of ticks) into Parquet + coverage."""
    import time as _time
    from datetime import timedelta

    from moonie import collector

    worker = _worker(account, token, timeout_s=120)
    source = f"{account.account_ref}:{account.expected_server}"
    report: dict[str, Any] = {
        "account_ref": account.account_ref,
        "symbol": symbol,
        "requested": {"from_utc": start.isoformat(), "to_utc": end.isoformat()},
        "bars": {},
    }
    try:
        for tf in tfs:
            t0 = _time.perf_counter()
            fetched = collector.fetch_bars(
                worker, symbol, tf, start, end, now=datetime.now(UTC), source_name=source
            )
            collector.write_bars(DATA_ROOT, symbol, tf, fetched.rows)
            report["bars"][tf] = {
                "fetched": len(fetched.rows),
                "queries": fetched.queries,
                "dropped_out_of_range": fetched.dropped_out_of_range,
                "dropped_unclosed": fetched.dropped_unclosed,
                "seconds": round(_time.perf_counter() - t0, 1),
                "coverage": collector.bar_coverage(collector.read_bars(DATA_ROOT, symbol, tf), tf),
            }
        ticks: list[dict[str, Any]] = []
        quota = tick_quota_gb * 2**30
        today = datetime.now(UTC).date()
        for back in range(tick_days, -1, -1):
            day = today - timedelta(days=back)
            if collector.dir_size_bytes(DATA_ROOT / "raw" / "ticks") > quota:
                ticks.append({"date": day.isoformat(), "skipped": "TICK_QUOTA_EXCEEDED"})
                break
            t0 = _time.perf_counter()
            rows = collector.fetch_ticks(
                worker, symbol, day, now=datetime.now(UTC), source_name=source
            )
            collector.write_ticks(DATA_ROOT, symbol, day, rows)
            ticks.append(
                {
                    "date": day.isoformat(),
                    "ticks": len(rows),
                    "seconds": round(_time.perf_counter() - t0, 1),
                }
            )
        report["ticks_fetch"] = ticks
        report["ticks_coverage"] = collector.tick_coverage(DATA_ROOT, symbol)
        report["data_root_bytes"] = collector.dir_size_bytes(DATA_ROOT / "raw")
    finally:
        worker.close()
    report["saved_to"] = str(_save_report("collect", account.account_ref, report))
    return report


def replay_check(
    account: Account, symbol: str, tfs: list[str], sample_days: int, token: str
) -> dict[str, Any]:
    """T13: stored Parquet vs a fresh broker query, on evenly spread stored days."""
    from datetime import date

    from moonie import collector

    worker = _worker(account, token, timeout_s=120)
    now = datetime.now(UTC)
    out: dict[str, Any] = {"account_ref": account.account_ref, "symbol": symbol, "tfs": {}}
    try:
        for tf in tfs:
            paths = sorted(collector.bar_dir(DATA_ROOT, symbol, tf).glob("date=*.parquet"))
            step = max(1, len(paths) // sample_days)
            days = [date.fromisoformat(p.stem.removeprefix("date=")) for p in paths[::step]]
            out["tfs"][tf] = collector.verify_bars(DATA_ROOT, worker, symbol, tf, days, now=now)
    finally:
        worker.close()
    out["saved_to"] = str(_save_report("replay_check", account.account_ref, out))
    return out


def bench(
    account: Account, config: MoonieConfig, symbol: str, n: int, window_s: float, token: str
) -> dict[str, Any]:
    """T14 read-path latency and T15 resources of the running POC processes."""
    from moonie import bench as b

    if account.worker_url is None:
        raise ValueError(f"{account.account_ref}: no worker")
    gateway_url = f"http://{config.gateway.host}:{config.gateway.port}"
    terminal_dir = str(account.terminal_path or "").rsplit("\\", 1)[0]
    result = {
        "measured_at_utc": datetime.now(UTC).isoformat(),
        "account_ref": account.account_ref,
        "latency": b.latency(
            account.worker_url, gateway_url, account.account_ref, symbol, token, n
        ),
        "resources": b.resources(
            {
                "terminal": (f"{terminal_dir}\\terminal64.exe",),
                "worker": ("moonie.mt5_worker",),
                "gateway": ("moonie gateway serve", "moonie.cli gateway serve"),
            },
            window_s,
        ),
    }
    result["saved_to"] = str(_save_report("bench", account.account_ref, result))
    return result
