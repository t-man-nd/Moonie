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
