"""Order lifecycle tests on XM Demo 1 (plan §5 option A, §6 T03–T09, T11b, T15, T18, T19).

Runs against the real worker(s) and a Gateway process it starts and kills itself.
Limits (Host decision #17): pendings far from price, at most 2 market orders here
(cap 5 in the `poc_lifecycle` profile), SL ≤ 3 USD at 0.01 lot, closed at once.

Run: .venv/bin/python scripts/demo_lifecycle.py   (worker demo1 must be running,
AlgoTrading on). Demo 2 worker is optional (isolation check, read-only).
Evidence: ~/moonie-data/reports/<stamp>_demo1_lifecycle.json
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "configs" / "accounts.yaml"
SCRATCH = Path(os.environ.get("MOONIE_SCRATCH", "/tmp")) / "moonie-lifecycle"
GATEWAY = "http://127.0.0.1:18800"
SYMBOL = "GOLD"
TOKEN = (Path.home() / ".config/moonie/gateway.token").read_text().strip()
H = {"Authorization": f"Bearer {TOKEN}"}
MAGIC = 26120001

results: list[dict[str, Any]] = []
_proc: subprocess.Popen[bytes] | None = None
_run = datetime.now(UTC).strftime("%H%M%S")


def key(name: str) -> str:
    return f"poc-{_run}-{name}"


def record(test: str, what: str, expected: str, actual: Any, ok: bool) -> None:
    results.append({"test": test, "what": what, "expected": expected, "actual": actual, "pass": ok})
    print(f"[{'PASS' if ok else 'FAIL'}] {test}: {what} -> {actual}", flush=True)


# --- processes -----------------------------------------------------------------------


def config_variant(name: str, **limits: Any) -> Path:
    data = yaml.safe_load(CONFIG.read_text())
    data["limits"].update(limits)
    for acc in data["accounts"]:
        if acc["account_ref"] == "demo1":
            acc["risk_profile"] = "poc_lifecycle"
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True))
    path.chmod(0o600)
    return path


def start_gateway(config: Path, fault: bool = False) -> None:
    global _proc
    env = {**os.environ}
    if fault:
        env["MOONIE_FAULT_CRASH_AFTER_SEND"] = "1"
    log = open(SCRATCH / "gateway.log", "ab")  # noqa: SIM115 - lives with the process
    _proc = subprocess.Popen(
        [str(REPO / ".venv/bin/moonie"), "gateway", "serve", "--config", str(config)],
        cwd=REPO,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    for _ in range(60):
        try:
            httpx.get(f"{GATEWAY}/health/demo1", headers=H, timeout=2).raise_for_status()
            return
        except httpx.HTTPError:
            time.sleep(0.5)
    raise RuntimeError("gateway did not start")


def kill_gateway(hard: bool = False) -> None:
    global _proc
    if _proc is None:
        return
    _proc.send_signal(signal.SIGKILL if hard else signal.SIGTERM)
    _proc.wait(timeout=20)
    _proc = None


# --- calls ---------------------------------------------------------------------------


def gw(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    r = httpx.request(method, f"{GATEWAY}{path}", headers=H, json=body, timeout=30)
    data: dict[str, Any] = r.json()
    return data


def submit(
    name: str, side: str, kind: str, sl: float, tp: float, price: float = 0.0, volume: float = 0.01
) -> dict[str, Any]:
    return gw(
        "POST",
        "/submit",
        {
            "account_ref": "demo1",
            "idempotency_key": key(name),
            "symbol": SYMBOL,
            "side": side,
            "kind": kind,
            "volume": volume,
            "sl": sl,
            "tp": tp,
            "price": price,
        },
    )


def worker(port: int, path: str) -> Any:
    r = httpx.get(f"http://127.0.0.1:{port}{path}", headers=H, timeout=30)
    r.raise_for_status()
    return r.json()


def bot_items(port: int = 18801) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    snap = worker(port, "/snapshot")
    return (
        [o for o in snap["orders"] if o["magic"] == MAGIC],
        [p for p in snap["positions"] if p["magic"] == MAGIC],
    )


def tick() -> tuple[float, float]:
    t = worker(18801, f"/tick/{SYMBOL}")
    return float(t["bid"]), float(t["ask"])


def far_limit(name: str) -> dict[str, Any]:
    bid, _ = tick()
    price = round(bid - 150, 2)
    return submit(
        name, "BUY", "LIMIT", sl=round(price - 2.5, 2), tp=round(price + 4.0, 2), price=price
    )


# --- tests ---------------------------------------------------------------------------


def preflight() -> None:
    health = worker(18801, "/health")
    if not health["trade_allowed"]:
        sys.exit("AlgoTrading is off in the Moonie Demo 1 terminal; nothing was sent.")
    orders, positions = bot_items()
    if orders or positions:
        sys.exit(f"bot orders/positions already open: {orders} {positions}")


def run() -> None:
    preflight()
    demo2_before = None
    try:
        demo2_before = worker(18802, "/snapshot")
    except httpx.HTTPError:
        print("demo2 worker not running: isolation check skipped")

    main_cfg = config_variant("main")
    start_gateway(main_cfg)
    confirmed = gw("POST", "/build/demo1/confirm")
    health = gw("GET", "/health/demo1")
    record(
        "setup",
        "build confirmed + health",
        "trade_allowed, identity_ok, unlocked",
        {
            "build": confirmed,
            "trade_allowed": health["trade_allowed"],
            "identity_ok": health["identity_ok"],
            "locked": health["startup_locked"],
        },
        health["trade_allowed"] and health["identity_ok"] and not health["startup_locked"],
    )

    # T04 sizing: SL 10 USD at 0.01 lot = 10 USD > 3 USD budget; lot above cap.
    _, ask = tick()
    r = submit("t04-size", "BUY", "MARKET", sl=round(ask - 10, 2), tp=round(ask + 20, 2))
    record(
        "T04",
        "market BUY SL 10 USD",
        "BLOCKED VOLUME_BELOW_MIN",
        r,
        r["reason"] == "VOLUME_BELOW_MIN" and not r["sent_to_worker"],
    )
    r = submit("t04-lot", "BUY", "MARKET", sl=round(ask - 1, 2), tp=round(ask + 2, 2), volume=0.02)
    record(
        "T04",
        "volume 0.02",
        "BLOCKED LOT_ABOVE_CAP",
        r,
        r["reason"] == "LOT_ABOVE_CAP" and not r["sent_to_worker"],
    )
    r = submit("t04-rr", "BUY", "MARKET", sl=round(ask - 2, 2), tp=round(ask + 2, 2))
    record("T04", "net R:R 1.0", "BLOCKED RR_BELOW_MIN", r, r["reason"] == "RR_BELOW_MIN")

    # T05 + T11b + T19: same key twice at once → one broker order.
    bid, _ = tick()
    price = round(bid - 150, 2)
    body = {
        "account_ref": "demo1",
        "idempotency_key": key("t05"),
        "symbol": SYMBOL,
        "side": "BUY",
        "kind": "LIMIT",
        "volume": 0.01,
        "price": price,
        "sl": round(price - 2.5, 2),
        "tp": round(price + 4.0, 2),
    }
    out: list[dict[str, Any]] = []
    threads = [
        threading.Thread(target=lambda: out.append(gw("POST", "/submit", body))) for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    orders, _ = bot_items()
    record(
        "T05",
        "same idempotency key sent twice concurrently",
        "1 broker order",
        {"results": out, "bot_orders": len(orders)},
        len(orders) == 1,
    )
    ticket = orders[0]["ticket"] if orders else 0
    comment = orders[0]["comment"] if orders else ""
    record(
        "T11b",
        "comment read back from orders_get",
        "starts with mn:",
        comment,
        comment.startswith("mn:"),
    )
    r = far_limit("t19")
    record(
        "T19",
        "second order on GOLD",
        "BLOCKED DUPLICATE_EXPOSURE",
        r,
        r["reason"] == "DUPLICATE_EXPOSURE" and not r["sent_to_worker"],
    )

    # T18 modify limit: tighten SL once, then again at once.
    sl1 = round(price - 2.0, 2)
    r1 = gw(
        "POST",
        "/modify",
        {
            "account_ref": "demo1",
            "idempotency_key": key("t18-m1"),
            "ticket": ticket,
            "sl": sl1,
            "tp": round(price + 4.0, 2),
        },
    )
    r2 = gw(
        "POST",
        "/modify",
        {
            "account_ref": "demo1",
            "idempotency_key": key("t18-m2"),
            "ticket": ticket,
            "sl": round(price - 1.8, 2),
            "tp": round(price + 4.0, 2),
        },
    )
    orders, _ = bot_items()
    record(
        "T18",
        "modify twice within 60 s",
        "1st ACCEPTED, 2nd BLOCKED MODIFY_LIMIT",
        {"first": r1, "second": r2, "sl_now": orders[0]["sl"] if orders else None},
        r1["state"] == "ACCEPTED"
        and r2["reason"] == "MODIFY_LIMIT"
        and bool(orders)
        and abs(orders[0]["sl"] - sl1) < 1e-6,
    )

    # T08: stop cancels bot pendings and blocks opens.
    stop = gw("POST", "/stop/demo1", {"on": True})
    orders, _ = bot_items()
    r = far_limit("t08")
    record(
        "T08",
        "stop on",
        "bot pending cancelled; new order BLOCKED STOP_ACTIVE",
        {"stop": stop, "bot_orders": len(orders), "submit": r},
        not orders and r["reason"] == "STOP_ACTIVE",
    )

    # T09: restart with stop on → still stopped after reconcile.
    kill_gateway()
    start_gateway(main_cfg)
    health = gw("GET", "/health/demo1")
    r = far_limit("t09")
    record(
        "T09",
        "gateway restart while stop on",
        "stop_on, BLOCKED STOP_ACTIVE",
        {"stop_on": health["stop_on"], "submit": r},
        health["stop_on"] and r["reason"] == "STOP_ACTIVE",
    )
    gw("POST", "/stop/demo1", {"on": False})

    # T03 (worker side): spread limit below the live spread.
    kill_gateway()
    start_gateway(config_variant("tight_spread", max_spread_points=5))
    _, ask = tick()
    r = submit("t03", "BUY", "MARKET", sl=round(ask - 2, 2), tp=round(ask + 3.5, 2))
    _, positions = bot_items()
    record(
        "T03",
        "market BUY with max spread 5 points",
        "SPREAD_TOO_WIDE, no position",
        r,
        r["reason"] == "SPREAD_TOO_WIDE" and not positions,
    )

    # T07: worker timeout shorter than a real order_send → UNKNOWN, blocks, reconciles.
    kill_gateway()
    start_gateway(config_variant("short_timeout", worker_timeout_s=0.05))
    r = far_limit("t07")
    r_next = far_limit("t07-next")
    record(
        "T07",
        "send with 50 ms timeout",
        "UNKNOWN, next open BLOCKED",
        {"first": r, "next": r_next},
        r["state"] == "UNKNOWN" and r_next["state"] == "BLOCKED",
    )
    kill_gateway()
    start_gateway(main_cfg)  # startup reconcile
    health = gw("GET", "/health/demo1")
    orders, _ = bot_items()
    record(
        "T07",
        "restart + reconcile",
        "0 UNKNOWN left, at most 1 bot order",
        {"unknown_intents": health["unknown_intents"], "bot_orders": len(orders)},
        health["unknown_intents"] == 0 and len(orders) <= 1,
    )
    for o in orders:
        gw(
            "POST",
            "/cancel",
            {
                "account_ref": "demo1",
                "idempotency_key": key(f"c{o['ticket']}"),
                "ticket": o["ticket"],
            },
        )

    # T06: kill -9 the Gateway while a send is in flight, restart, resend same key.
    bid, _ = tick()
    price = round(bid - 150, 2)
    body = {
        "account_ref": "demo1",
        "idempotency_key": key("t06"),
        "symbol": SYMBOL,
        "side": "BUY",
        "kind": "LIMIT",
        "volume": 0.01,
        "price": price,
        "sl": round(price - 2.5, 2),
        "tp": round(price + 4.0, 2),
    }
    t = threading.Thread(target=lambda: _quiet(lambda: gw("POST", "/submit", body)))
    t.start()
    time.sleep(0.08)
    kill_gateway(hard=True)
    t.join()
    start_gateway(main_cfg)
    again = gw("POST", "/submit", body)
    orders, _ = bot_items()
    record(
        "T06",
        "kill -9 at a random point of the submit, restart, resend same key",
        "at most 1 broker order; resend is a duplicate with a final answer (not NEW)",
        {"resend": again, "bot_orders": len(orders)},
        len(orders) <= 1 and again.get("duplicate") is True and again.get("state") != "NEW",
    )
    for o in orders:
        gw(
            "POST",
            "/cancel",
            {
                "account_ref": "demo1",
                "idempotency_key": key(f"c{o['ticket']}"),
                "ticket": o["ticket"],
            },
        )

    # Market lifecycle (option A): 2 market orders, SL 2 USD (= 2 USD risk), closed at once.
    for i, side in enumerate(("BUY", "SELL")):
        bid, ask = tick()
        if side == "BUY":
            r = submit(f"mkt{i}", side, "MARKET", sl=round(ask - 2, 2), tp=round(ask + 3.5, 2))
        else:
            r = submit(f"mkt{i}", side, "MARKET", sl=round(bid + 2, 2), tp=round(bid - 3.5, 2))
        _, positions = bot_items()
        closed = None
        if r.get("broker_ticket"):
            closed = gw(
                "POST",
                "/close",
                {
                    "account_ref": "demo1",
                    "idempotency_key": key(f"close{i}"),
                    "ticket": r["broker_ticket"],
                },
            )
        _, after = bot_items()
        record(
            "lifecycle",
            f"market {side} 0.01 → close",
            "ACCEPTED, position, closed",
            {
                "open": r,
                "positions_open": len(positions),
                "close": closed,
                "positions_after": len(after),
            },
            r["state"] == "ACCEPTED"
            and len(positions) == 1
            and closed is not None
            and closed["state"] == "ACCEPTED"
            and not after,
        )

    orders, positions = bot_items()
    record(
        "cleanup",
        "no bot order or position left",
        "0 / 0",
        {"orders": len(orders), "positions": len(positions)},
        not orders and not positions,
    )
    if demo2_before is not None:
        demo2_after = worker(18802, "/snapshot")
        same = (demo2_before["orders"], demo2_before["positions"]) == (
            demo2_after["orders"],
            demo2_after["positions"],
        )
        record(
            "T15",
            "Demo 2 snapshot before vs after",
            "unchanged",
            {"orders": len(demo2_after["orders"]), "positions": len(demo2_after["positions"])},
            same,
        )


def run_t06() -> None:
    """T06 on the broker: the Gateway dies right after the worker answered."""
    preflight()
    main_cfg = config_variant("main")
    start_gateway(main_cfg)  # startup reconcile closes NEW intents of earlier crashes
    kill_gateway()
    bid, _ = tick()
    price = round(bid - 150, 2)
    body = {
        "account_ref": "demo1",
        "idempotency_key": key("t06-after-send"),
        "symbol": SYMBOL,
        "side": "BUY",
        "kind": "LIMIT",
        "volume": 0.01,
        "price": price,
        "sl": round(price - 2.5, 2),
        "tp": round(price + 4.0, 2),
    }
    start_gateway(main_cfg, fault=True)
    crashed: list[str] = []
    try:
        gw("POST", "/submit", body)
    except httpx.HTTPError as exc:
        crashed.append(type(exc).__name__)
    assert _proc is not None
    exit_code = _proc.wait(timeout=20)
    orders_after_crash, _ = bot_items()
    globals()["_proc"] = None
    start_gateway(main_cfg)
    again = gw("POST", "/submit", body)
    orders, _ = bot_items()
    record(
        "T06",
        "gateway exits right after send (fault hook), restart, resend same key",
        "exactly 1 broker order; resend is a duplicate",
        {
            "gateway_exit": exit_code,
            "client_error": crashed,
            "orders_after_crash": len(orders_after_crash),
            "resend": again,
            "bot_orders": len(orders),
        },
        exit_code == 9
        and len(orders_after_crash) == 1
        and len(orders) == 1
        and again.get("duplicate") is True,
    )
    for o in orders:
        gw(
            "POST",
            "/cancel",
            {
                "account_ref": "demo1",
                "idempotency_key": key(f"c{o['ticket']}"),
                "ticket": o["ticket"],
            },
        )
    orders, positions = bot_items()
    record(
        "cleanup",
        "no bot order or position left",
        "0 / 0",
        {"orders": len(orders), "positions": len(positions)},
        not orders and not positions,
    )


def _quiet(fn: Any) -> None:
    with contextlib.suppress(httpx.HTTPError):
        fn()


def main() -> int:
    try:
        run_t06() if "--only-t06" in sys.argv else run()
    finally:
        kill_gateway()
        out_dir = Path.home() / "moonie-data" / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = out_dir / f"{stamp}_demo1_lifecycle.json"
        path.write_text(json.dumps(results, indent=2, default=str))
        print(f"saved {path}")
    return 0 if results and all(r["pass"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
