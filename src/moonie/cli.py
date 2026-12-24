"""`moonie` command line (brief 5: minimal operation CLI).

Local commands work without a Gateway:
    moonie config check configs/accounts.yaml
    moonie time [--utc 2026-01-14T10:00:00Z]
    moonie token init

Target-machine operations (config default: configs/accounts.yaml):
    moonie worker run demo1          start the mt5_worker under Wine (foreground)
    moonie gateway serve             reconcile, then serve the Gateway on 127.0.0.1
    moonie probe demo1 GOLD          T11 read-only snapshot (no orders)

Gateway commands call the Gateway over HTTP with the token:
    moonie health demo1
    moonie submit demo1 KEY GOLD BUY LIMIT 0.01 --price 3900 --sl 3890 --tp 3930
    moonie modify demo1 KEY TICKET --sl ... --tp ... [--price ...]
    moonie cancel|close demo1 KEY TICKET
    moonie reconcile demo1
    moonie stop demo1 on|off
    moonie session-end demo1         stop on, cancel/close bot orders, check flat (exit 3 if not)
    moonie build-confirm demo1
    moonie resolve demo1 INTENT_ID
"""

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from moonie.config import load_config
from moonie.service import DEFAULT_TOKEN_PATH, read_token, write_new_token
from moonie.timeconv import expected_server_offset, format_vietnam

DEFAULT_URL = "http://127.0.0.1:18800"
DEFAULT_CONFIG = Path("configs/accounts.yaml")


def _print(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moonie", description="Moonie v0.0 POC")
    parser.add_argument("--url", default=DEFAULT_URL, help="Gateway URL (loopback)")
    sub = parser.add_subparsers(dest="command", required=True)

    config = sub.add_parser("config", help="config tools")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    check = config_sub.add_parser("check", help="validate an accounts.yaml")
    check.add_argument("path", type=Path)

    time = sub.add_parser("time", help="show UTC, expected server time and Vietnam time")
    time.add_argument("--utc", help="ISO time (default: now)")

    token = sub.add_parser("token", help="gateway token")
    token.add_argument("action", choices=["init"])

    worker = sub.add_parser("worker", help="run an mt5_worker under Wine")
    worker.add_argument("action", choices=["run", "command"])
    worker.add_argument("account_ref")
    worker.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    gateway = sub.add_parser("gateway", help="serve the Gateway")
    gateway.add_argument("action", choices=["serve"])
    gateway.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    probe = sub.add_parser("probe", help="T11 read-only snapshot through the worker")
    probe.add_argument("account_ref")
    probe.add_argument("symbol")
    probe.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    check = sub.add_parser("order-check", help="read-only order_check sample (sends nothing)")
    check.add_argument("account_ref")
    check.add_argument("symbol")
    check.add_argument("--sl-usd", type=float, default=5.0)
    check.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    collect = sub.add_parser("collect", help="backfill bars/ticks to Parquet + coverage (T12)")
    collect.add_argument("account_ref")
    collect.add_argument("symbol")
    collect.add_argument("--tf", default="M15,H4")
    collect.add_argument("--from", dest="start", required=True, help="UTC date, e.g. 2022-01-01")
    collect.add_argument("--to", dest="end", help="UTC date (default: now)")
    collect.add_argument("--tick-days", type=int, default=0)
    collect.add_argument("--tick-quota-gb", type=float, default=5.0)
    collect.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    replay = sub.add_parser("replay-check", help="stored Parquet vs fresh broker data (T13)")
    replay.add_argument("account_ref")
    replay.add_argument("symbol")
    replay.add_argument("--tf", default="M15,H4")
    replay.add_argument("--sample-days", type=int, default=30)
    replay.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    bench = sub.add_parser("bench", help="read-path latency and CPU/RAM (T14, T15)")
    bench.add_argument("account_ref")
    bench.add_argument("symbol")
    bench.add_argument("-n", type=int, default=500)
    bench.add_argument("--window-s", type=float, default=60.0)
    bench.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    for name in ("health", "reconcile", "build-confirm", "session-end"):
        sub.add_parser(name).add_argument("account_ref")

    submit = sub.add_parser("submit", help="open an order (Demo 1 only)")
    for arg in ("account_ref", "idempotency_key", "symbol"):
        submit.add_argument(arg)
    submit.add_argument("side", choices=["BUY", "SELL"])
    submit.add_argument("kind", choices=["MARKET", "LIMIT", "STOP"])
    submit.add_argument("volume", type=float)
    submit.add_argument("--price", type=float, default=0.0)
    submit.add_argument("--sl", type=float, required=True)
    submit.add_argument("--tp", type=float, required=True)

    modify = sub.add_parser("modify")
    modify.add_argument("account_ref")
    modify.add_argument("idempotency_key")
    modify.add_argument("ticket", type=int)
    modify.add_argument("--sl", type=float, required=True)
    modify.add_argument("--tp", type=float, required=True)
    modify.add_argument("--price", type=float, default=0.0)

    for name in ("cancel", "close"):
        p = sub.add_parser(name)
        p.add_argument("account_ref")
        p.add_argument("idempotency_key")
        p.add_argument("ticket", type=int)

    stop = sub.add_parser("stop")
    stop.add_argument("account_ref")
    stop.add_argument("state", choices=["on", "off"])

    resolve = sub.add_parser("resolve", help="Host confirms an UNKNOWN intent was not sent")
    resolve.add_argument("account_ref")
    resolve.add_argument("intent_id")
    return parser


OPS_COMMANDS = ("worker", "gateway", "probe", "order-check", "collect", "replay-check", "bench")


def _utc_date(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _local(args: argparse.Namespace) -> int | None:
    """Commands that do not need the Gateway. None means 'not local'."""
    if args.command == "config":
        try:
            config = load_config(args.path)
        except (ValidationError, OSError) as exc:
            print(f"INVALID: {exc}", file=sys.stderr)
            return 1
        _print(
            [
                {
                    "account_ref": a.account_ref,
                    "mode": a.mode.value,
                    "execution_enabled": a.execution_enabled,
                    "max_lot_per_order": a.max_lot_per_order,
                }
                for a in config.accounts
            ]
        )
        return 0
    if args.command == "time":
        at = datetime.fromisoformat(args.utc) if args.utc else datetime.now(UTC)
        at = at.astimezone(UTC)
        offset = expected_server_offset(at)
        _print(
            {
                "utc": at.isoformat(),
                "server_expected": (at + offset).replace(tzinfo=None).isoformat(),
                "server_offset_h": offset.total_seconds() / 3600,
                "vietnam": format_vietnam(at),
            }
        )
        return 0
    if args.command == "token":
        print(f"token written to {write_new_token()} (mode 600)")
        return 0
    if args.command in OPS_COMMANDS:
        return _ops(args)
    return None


def _ops(args: argparse.Namespace) -> int:
    from moonie import ops

    config = load_config(args.config)
    if args.command == "gateway":
        ops.serve(config)
        return 0
    account = config.account(args.account_ref)
    if account is None:
        print(f"unknown account {args.account_ref}", file=sys.stderr)
        return 1
    if args.command == "probe":
        _print(ops.probe(account, args.symbol, read_token(), config.limits.worker_timeout_s))
        return 0
    if args.command == "order-check":
        _print(ops.order_check_sample(account, config, args.symbol, args.sl_usd, read_token()))
        return 0
    if args.command == "collect":
        start = _utc_date(args.start)
        end = _utc_date(args.end) if args.end else datetime.now(UTC)
        tfs = args.tf.split(",")
        report = ops.collect(
            account, args.symbol, tfs, start, end, args.tick_days, args.tick_quota_gb, read_token()
        )
        _print(report)
        return 0
    if args.command == "replay-check":
        result = ops.replay_check(
            account, args.symbol, args.tf.split(","), args.sample_days, read_token()
        )
        _print(result)
        bad = sum(t["mismatched"] + t["missing_in_store"] for t in result["tfs"].values())
        return 3 if bad else 0
    if args.command == "bench":
        _print(ops.bench(account, config, args.symbol, args.n, args.window_s, read_token()))
        return 0
    argv, env = ops.worker_command(account, ops.port_of(account))
    if args.action == "command":
        print(" ".join(argv))
        return 0
    os.execvpe(argv[0], argv, env)  # replaces this process; never returns


def _remote(args: argparse.Namespace, client: httpx.Client) -> httpx.Response:
    ref = getattr(args, "account_ref", None)
    match args.command:
        case "health":
            return client.get(f"/health/{ref}")
        case "reconcile":
            return client.post(f"/reconcile/{ref}")
        case "build-confirm":
            return client.post(f"/build/{ref}/confirm")
        case "session-end":
            return client.post(f"/session-end/{ref}")
        case "stop":
            return client.post(f"/stop/{ref}", json={"on": args.state == "on"})
        case "resolve":
            return client.post(f"/resolve/{ref}/{args.intent_id}")
        case "submit":
            body = {
                k: getattr(args, k)
                for k in ("account_ref", "idempotency_key", "symbol", "side", "kind")
            }
            body |= {"volume": args.volume, "price": args.price, "sl": args.sl, "tp": args.tp}
            return client.post("/submit", json=body)
        case "modify":
            body = {"account_ref": ref, "idempotency_key": args.idempotency_key}
            body |= {"ticket": args.ticket, "sl": args.sl, "tp": args.tp, "price": args.price}
            return client.post("/modify", json=body)
        case "cancel" | "close":
            body = {"account_ref": ref, "idempotency_key": args.idempotency_key}
            return client.post(f"/{args.command}", json=body | {"ticket": args.ticket})
    raise ValueError(args.command)  # pragma: no cover - argparse restricts choices


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    args = _parser().parse_args(argv)
    local = _local(args)
    if local is not None:
        return local
    if client is None:
        try:
            token = read_token()
        except (OSError, PermissionError) as exc:
            print(f"cannot read token ({DEFAULT_TOKEN_PATH}): {exc}", file=sys.stderr)
            return 2
        client = httpx.Client(
            base_url=args.url, headers={"Authorization": f"Bearer {token}"}, timeout=30
        )
    try:
        response = _remote(args, client)
    except httpx.HTTPError as exc:
        print(f"gateway unreachable: {exc}", file=sys.stderr)
        return 2
    _print(response.json())
    if response.status_code >= 400:
        return 1
    body = response.json()
    blocked = isinstance(body, dict) and (
        body.get("state") in ("BLOCKED", "REJECTED", "UNKNOWN") or body.get("flat") is False
    )
    return 3 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
