"""Extra Demo 1 checks: T03 stale quote, T18 NOT_OWNER, T08 with a position and a
Host-like order. Runs a test Gateway on 127.0.0.1:18810 with its own state DB, so a
Gateway already serving on 18800 (soak) is not touched.

The "Host order" is simulated: a far BUY LIMIT with magic 0 sent straight to the
worker (not through the Gateway), cancelled at the end. One market order only
(risk cap A: the 5th and last of the POC).
Run: .venv/bin/python scripts/demo_extra.py
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_lifecycle as d

d.GATEWAY = "http://127.0.0.1:18810"
STATE = d.SCRATCH / "extra_state.sqlite"


def variant(name: str, **limits: Any) -> Path:
    path = d.config_variant(name, **limits)
    data = yaml.safe_load(path.read_text())
    data["gateway"]["port"] = 18810
    data["gateway"]["state_db"] = str(STATE)
    data["risk_profiles"]["poc_lifecycle"]["max_market_opens"] = 1
    path.write_text(yaml.safe_dump(data, allow_unicode=True))
    return path


def worker_send(body: dict[str, Any]) -> dict[str, Any]:
    r = httpx.post("http://127.0.0.1:18801/send", headers=d.H, json=body, timeout=30)
    r.raise_for_status()
    data: dict[str, Any] = r.json()
    return data


def host_like_order(price: float) -> int:
    account = yaml.safe_load(d.CONFIG.read_text())["accounts"][0]
    result = worker_send(
        {
            "action": "OPEN",
            "expected_login": account["expected_login"],
            "expected_server": account["expected_server"],
            "magic": 0,
            "symbol": d.SYMBOL,
            "comment": "host-sim",
            "side": "BUY",
            "kind": "LIMIT",
            "volume": 0.01,
            "price": price,
            "sl": round(price - 2.5, 2),
            "tp": round(price + 4.0, 2),
            "max_lot": 0.01,
        }
    )
    return int(result["order_ticket"])


def host_orders() -> list[dict[str, Any]]:
    return [o for o in d.worker(18801, "/snapshot")["orders"] if o["magic"] == 0]


def run() -> None:
    d.preflight()
    # T03 on the broker: quote age limit 1 ms → every real tick is "stale".
    d.start_gateway(variant("extra_stale", max_quote_age_ms=1))
    d.gw("POST", "/build/demo1/confirm")
    _, ask = d.tick()
    r = d.submit("x-t03", "BUY", "MARKET", sl=round(ask - 2, 2), tp=round(ask + 3.5, 2))
    _, positions = d.bot_items()
    d.record(
        "T03",
        "market BUY with quote age limit 1 ms",
        "QUOTE_STALE, no position",
        r,
        r["reason"] == "QUOTE_STALE" and not positions,
    )
    d.kill_gateway()

    d.start_gateway(variant("extra_main"))
    d.gw("POST", "/build/demo1/confirm")
    bid, _ = d.tick()
    host_ticket = host_like_order(round(bid - 200, 2))
    before = host_orders()
    m = d.gw(
        "POST",
        "/modify",
        {
            "account_ref": "demo1",
            "idempotency_key": d.key("x-m"),
            "ticket": host_ticket,
            "sl": round(bid - 201, 2),
            "tp": round(bid - 190, 2),
        },
    )
    c = d.gw(
        "POST",
        "/cancel",
        {"account_ref": "demo1", "idempotency_key": d.key("x-c"), "ticket": host_ticket},
    )
    after = host_orders()
    d.record(
        "T18",
        "bot modify/cancel on a Host-like order (magic 0)",
        "NOT_OWNER twice, Host order unchanged",
        {"modify": m, "cancel": c, "host_orders": len(after)},
        m["reason"] == "NOT_OWNER" and c["reason"] == "NOT_OWNER" and before == after,
    )

    # T08 with a position: stop keeps the position and its SL, leaves the Host order,
    # blocks opens, still allows close.
    _, ask = d.tick()
    opened = d.submit("x-mkt", "BUY", "MARKET", sl=round(ask - 2, 2), tp=round(ask + 3.5, 2))
    _, pos_before = d.bot_items()
    stop = d.gw("POST", "/stop/demo1", {"on": True})
    _, pos_after = d.bot_items()
    blocked = d.far_limit("x-t08-open")
    host_after_stop = host_orders()
    closed = d.gw(
        "POST",
        "/close",
        {
            "account_ref": "demo1",
            "idempotency_key": d.key("x-close"),
            "ticket": opened.get("broker_ticket") or 0,
        },
    )
    _, pos_final = d.bot_items()
    d.gw("POST", "/stop/demo1", {"on": False})
    sl_kept = bool(pos_before) and bool(pos_after) and pos_after[0]["sl"] == pos_before[0]["sl"]
    d.record(
        "T08",
        "stop with a bot position and a Host-like order",
        "position + SL kept, Host order kept, open BLOCKED, close allowed",
        {
            "open": opened,
            "stop": stop,
            "position_sl": [p["sl"] for p in pos_after],
            "host_orders": len(host_after_stop),
            "open_while_stopped": blocked,
            "close": closed,
            "positions_after_close": len(pos_final),
        },
        opened["state"] == "ACCEPTED"
        and sl_kept
        and len(host_after_stop) == 1
        and blocked["reason"] == "STOP_ACTIVE"
        and closed["state"] == "ACCEPTED"
        and not pos_final,
    )

    # Clean the simulated Host order (magic 0) directly through the worker.
    account = yaml.safe_load(d.CONFIG.read_text())["accounts"][0]
    worker_send(
        {
            "action": "CANCEL",
            "expected_login": account["expected_login"],
            "expected_server": account["expected_server"],
            "magic": 0,
            "symbol": d.SYMBOL,
            "ticket": host_ticket,
        }
    )
    orders, positions = d.bot_items()
    d.record(
        "cleanup",
        "no bot or simulated Host order left",
        "0 / 0 / 0",
        {
            "bot_orders": len(orders),
            "bot_positions": len(positions),
            "host_orders": len(host_orders()),
        },
        not orders and not positions and not host_orders(),
    )


def main() -> int:
    try:
        run()
    finally:
        d.kill_gateway()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = Path.home() / "moonie-data" / "reports" / f"{stamp}_demo1_extra.json"
        path.write_text(json.dumps(d.results, indent=2, default=str))
        print(f"saved {path}")
    return 0 if d.results and all(r["pass"] for r in d.results) else 1


if __name__ == "__main__":
    sys.exit(main())
