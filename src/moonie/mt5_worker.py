"""mt5_worker: runs in Windows Python under Wine (plan §2.1, §2.5, docs/structure/03).

Standard library + `MetaTrader5` only. It translates Gateway requests into
MetaTrader5 calls and re-checks, right before sending: account, magic owner,
lot cap and quote freshness. It does not decide what to trade.

- One thread calls MetaTrader5. HTTP threads queue jobs; writes go first;
  the queue is bounded (full → WORKER_BUSY).
- Login comes from `accounts/demo.json#N`; `live.json` is refused before any
  file is opened. The password stays in memory and is never logged.
- Startup refuses to run when the terminal is logged into another account.

Run (from Linux): `moonie worker run demo1` builds the wine command line.
"""

import argparse
import hmac
import itertools
import json
import logging
import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from moonie import worker_rules
from moonie.secret_ref import load_secret
from moonie.wire import from_wire, to_wire
from moonie.worker_api import (
    AccountInfo,
    Action,
    BrokerOrder,
    BrokerPosition,
    BrokerSnapshot,
    OrderKind,
    OrderRequest,
    SendResult,
    Side,
    SymbolSpec,
    Tick,
    WorkerHealth,
)

log = logging.getLogger("mt5_worker")

PRIORITY_WRITE, PRIORITY_READ = 0, 1
QUEUE_MAX = 64
JOB_TIMEOUT_S = 30.0
RECONNECT_TRIES = 3

# MetaTrader5 enum values used here (documented constants of the package).
_ORDER_TYPES = {
    0: (Side.BUY, OrderKind.MARKET),
    1: (Side.SELL, OrderKind.MARKET),
    2: (Side.BUY, OrderKind.LIMIT),
    3: (Side.SELL, OrderKind.LIMIT),
    4: (Side.BUY, OrderKind.STOP),
    5: (Side.SELL, OrderKind.STOP),
}
_ORDER_TYPE_OF = {v: k for k, v in _ORDER_TYPES.items()}
_ORDER_STATES = ["STARTED", "PLACED", "CANCELED", "PARTIAL", "FILLED", "REJECTED", "EXPIRED"]


class WorkerBusy(Exception):
    pass


class Unavailable(Exception):
    """MT5 is not reachable; nothing was sent."""


class CallFailed(Exception):
    """MT5 answered, but refused the call (bad range, unknown symbol, ...)."""


class Ambiguous(Exception):
    """order_send gave no answer: the order may or may not exist."""


@dataclass(order=True)
class _Job:
    priority: int
    seq: int
    fn: Callable[[], Any] = field(compare=False)
    done: threading.Event = field(compare=False, default_factory=threading.Event)
    result: Any = field(compare=False, default=None)
    error: BaseException | None = field(compare=False, default=None)


@dataclass(frozen=True)
class WorkerSettings:
    terminal_path: str
    secret_ref: str
    repo_root: Path
    expected_login: int
    expected_server: str
    port: int
    token: str
    init_timeout_ms: int = 120_000


class MT5Worker:
    """Owns the MetaTrader5 connection and the single MT5 thread."""

    def __init__(self, mt5: Any, settings: WorkerSettings) -> None:
        self.mt5 = mt5
        self.settings = settings
        self._queue: queue.PriorityQueue[_Job] = queue.PriorityQueue(maxsize=QUEUE_MAX)
        self._seq = itertools.count()
        self._secret = load_secret(settings.repo_root, settings.secret_ref)
        self._thread = threading.Thread(target=self._loop, name="mt5", daemon=True)
        self.mt5_thread_id: int | None = None
        self.build = 0

    # --- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        """Connect and verify identity on the MT5 thread; raise on mismatch."""
        self._thread.start()
        self.call(self._connect_and_verify, write=True)

    def _connect_and_verify(self) -> None:
        secret_login = int(self._secret["mt_id"])
        if secret_login != self.settings.expected_login:
            raise SystemExit(worker_rules.REASON_ACCOUNT_MISMATCH)
        reason = self._attach_or_login()
        if reason:
            self.mt5.shutdown()
            raise SystemExit(worker_rules.REASON_ACCOUNT_MISMATCH)
        terminal = self.mt5.terminal_info()
        self.build = int(terminal.build)
        log.info("connected: build=%s trade_allowed=%s", terminal.build, terminal.trade_allowed)

    def _initialize(self, *, login: bool) -> None:
        credentials: dict[str, Any] = {}
        if login:
            credentials = {
                "login": int(self._secret["mt_id"]),
                "password": self._secret["password"],
                "server": self._secret["server"],
            }
        ok = self.mt5.initialize(
            path=self.settings.terminal_path,
            timeout=self.settings.init_timeout_ms,
            portable=True,
            **credentials,
        )
        if not ok:
            raise Unavailable(f"initialize failed: {self.mt5.last_error()}")

    def _account_reason(self) -> str | None:
        info = self.mt5.account_info()
        if info is None:
            raise Unavailable(f"account_info failed: {self.mt5.last_error()}")
        return worker_rules.account_reason(
            info.login, info.server, self.settings.expected_login, self.settings.expected_server
        )

    def _attach_or_login(self) -> str | None:
        """Attach without credentials first; log in only if the terminal is on
        another account. A login, even to the same account, can make MT5 turn
        AlgoTrading off ("disable algorithmic trading when the account has been
        changed", seen on XM Demo 2026-12-24)."""
        self._initialize(login=False)
        if not self._account_reason():
            return None
        log.info("terminal is on another account: logging in from the secret")
        self._initialize(login=True)
        return self._account_reason()

    def _ensure_connected(self) -> None:
        """Bounded reconnect with backoff (proposal MT5 §3.2)."""
        if self.mt5.terminal_info() is not None:
            return
        for attempt in range(RECONNECT_TRIES):
            time.sleep(2**attempt)
            try:
                if not self._attach_or_login():
                    log.info("reconnected after %d attempt(s)", attempt + 1)
                    return
            except Unavailable:
                continue
        raise Unavailable("terminal unreachable")

    # --- single MT5 thread -----------------------------------------------------

    def _loop(self) -> None:
        self.mt5_thread_id = threading.get_ident()
        while True:
            job = self._queue.get()
            try:
                job.result = job.fn()
            except BaseException as exc:  # handed back to the caller's thread
                job.error = exc
            finally:
                job.done.set()

    def call(self, fn: Callable[[], Any], *, write: bool = False) -> Any:
        job = _Job(PRIORITY_WRITE if write else PRIORITY_READ, next(self._seq), fn)
        try:
            self._queue.put_nowait(job)
        except queue.Full as exc:
            raise WorkerBusy from exc
        if not job.done.wait(JOB_TIMEOUT_S):
            raise TimeoutError("MT5 job timed out")
        if job.error is not None:
            raise job.error
        return job.result

    def busy(self) -> bool:
        return self._queue.qsize() >= QUEUE_MAX // 2

    # --- reads -----------------------------------------------------------------

    def health(self) -> WorkerHealth:
        terminal = self.mt5.terminal_info()
        if terminal is None:
            return WorkerHealth(connected=False, trade_allowed=False, terminal_build=self.build)
        account = self.mt5.account_info()
        trade_allowed = bool(terminal.trade_allowed) and bool(account and account.trade_expert)
        return WorkerHealth(
            connected=bool(terminal.connected),
            trade_allowed=trade_allowed,
            terminal_build=int(terminal.build),
            busy=self.busy(),
        )

    def account_info(self) -> AccountInfo:
        self._ensure_connected()
        a = self.mt5.account_info()
        if a is None:
            raise Unavailable(str(self.mt5.last_error()))
        return AccountInfo(
            login=a.login,
            server=a.server,
            currency=a.currency,
            balance=a.balance,
            equity=a.equity,
            margin_free=a.margin_free,
            leverage=a.leverage,
        )

    def _symbol(self, symbol: str) -> Any:
        self._ensure_connected()
        self.mt5.symbol_select(symbol, True)
        info = self.mt5.symbol_info(symbol)
        if info is None:
            raise CallFailed(f"symbol {symbol}: {self.mt5.last_error()}")
        return info

    def symbol_info(self, symbol: str) -> SymbolSpec:
        s = self._symbol(symbol)
        return SymbolSpec(
            name=s.name,
            digits=s.digits,
            point=s.point,
            contract_size=s.trade_contract_size,
            volume_min=s.volume_min,
            volume_max=s.volume_max,
            volume_step=s.volume_step,
            stops_level=s.trade_stops_level,
            freeze_level=s.trade_freeze_level,
        )

    def symbol_raw(self, symbol: str) -> dict[str, Any]:
        """Full symbol_info for snapshots (T11)."""
        return dict(self._symbol(symbol)._asdict())

    def tick(self, symbol: str) -> Tick:
        self._symbol(symbol)
        t = self.mt5.symbol_info_tick(symbol)
        if t is None:
            raise Unavailable(f"tick {symbol}: {self.mt5.last_error()}")
        return Tick(time_msc=int(t.time_msc), bid=float(t.bid), ask=float(t.ask))

    def calc_profit(
        self, symbol: str, side: Side, volume: float, p_open: float, p_close: float
    ) -> float:
        order_type = 0 if side is Side.BUY else 1
        value = self.mt5.order_calc_profit(order_type, symbol, volume, p_open, p_close)
        if value is None:
            raise Unavailable(f"order_calc_profit: {self.mt5.last_error()}")
        return float(value)

    def calc_margin(self, symbol: str, side: Side, volume: float, price: float) -> float:
        order_type = 0 if side is Side.BUY else 1
        value = self.mt5.order_calc_margin(order_type, symbol, volume, price)
        if value is None:
            raise Unavailable(f"order_calc_margin: {self.mt5.last_error()}")
        return float(value)

    def snapshot(self, history_from_server_s: int | None) -> BrokerSnapshot:
        self._ensure_connected()
        orders = [self._order(o) for o in (self.mt5.orders_get() or [])]
        positions = [self._position(p) for p in (self.mt5.positions_get() or [])]
        history: list[BrokerOrder] = []
        if history_from_server_s is not None:
            until = int(time.time()) + 2 * 86_400  # server clock runs ahead of UTC
            raw = self.mt5.history_orders_get(history_from_server_s, until) or []
            history = [self._order(o) for o in raw]
        return BrokerSnapshot(orders, positions, history)

    def bars(self, symbol: str, timeframe: int, from_s: int, to_s: int) -> list[dict[str, Any]]:
        self._symbol(symbol)
        rates = self.mt5.copy_rates_range(symbol, timeframe, from_s, to_s)
        if rates is None:
            raise CallFailed(f"copy_rates_range: {self.mt5.last_error()}")
        names = rates.dtype.names
        return [{n: row[n].item() for n in names} for row in rates]

    def ticks(self, symbol: str, from_s: int, to_s: int) -> list[dict[str, Any]]:
        self._symbol(symbol)
        data = self.mt5.copy_ticks_range(symbol, from_s, to_s, self.mt5.COPY_TICKS_ALL)
        if data is None:
            raise CallFailed(f"copy_ticks_range: {self.mt5.last_error()}")
        names = data.dtype.names
        return [{n: row[n].item() for n in names} for row in data]

    @staticmethod
    def _order(o: Any) -> BrokerOrder:
        side, kind = _ORDER_TYPES.get(o.type, (Side.BUY, OrderKind.MARKET))
        state = _ORDER_STATES[o.state] if 0 <= o.state < len(_ORDER_STATES) else str(o.state)
        return BrokerOrder(
            ticket=o.ticket,
            symbol=o.symbol,
            magic=o.magic,
            comment=o.comment,
            side=side,
            kind=kind,
            volume=o.volume_current or o.volume_initial,
            price=o.price_open,
            sl=o.sl,
            tp=o.tp,
            state=state,
            position_id=o.position_id,
        )

    @staticmethod
    def _position(p: Any) -> BrokerPosition:
        return BrokerPosition(
            ticket=p.ticket,
            identifier=p.identifier,
            symbol=p.symbol,
            magic=p.magic,
            comment=p.comment,
            side=Side.BUY if p.type == 0 else Side.SELL,
            volume=p.volume,
            price_open=p.price_open,
            sl=p.sl,
            tp=p.tp,
        )

    def check(self, req: OrderRequest) -> dict[str, Any]:
        """Read-only `order_check` for an OPEN request (T11, plan §5). Never sends.

        Runs the same worker-side checks as `send` except the quote freshness
        block, so a sample can be measured while the market is quiet.
        """
        if req.action is not Action.OPEN:
            raise CallFailed("check supports OPEN only")
        self._ensure_connected()
        a = self.mt5.account_info()
        if a is None:
            raise Unavailable("account_info unavailable")
        reason = worker_rules.account_reason(
            a.login, a.server, req.expected_login, req.expected_server
        ) or worker_rules.lot_reason(req.volume, req.max_lot)
        if reason:
            return {"reason": reason}
        # Quote age/spread limits do not apply to a measurement that sends nothing.
        relaxed = replace(req, max_quote_age_ms=10**12, max_spread_points=10**9)
        mt5_request, reason = self._build_request(relaxed)
        if reason:
            return {"reason": reason}
        result = self.mt5.order_check(mt5_request)
        if result is None:
            raise CallFailed(f"order_check: {self.mt5.last_error()}")
        out = {k: v for k, v in result._asdict().items() if k != "request"}
        out["request"] = {k: v for k, v in mt5_request.items() if k != "comment"}
        return out

    # --- writes (docs/structure/03 "một lệnh ghi") ------------------------------

    def send(self, req: OrderRequest) -> SendResult:
        self._ensure_connected()
        a = self.mt5.account_info()
        if a is None:
            raise Unavailable("account_info unavailable")
        reason = worker_rules.account_reason(
            a.login, a.server, req.expected_login, req.expected_server
        )
        if reason:
            return SendResult(retcode=0, reason=reason)

        if req.action is Action.OPEN:
            reason = worker_rules.lot_reason(req.volume, req.max_lot)
        else:
            target = self._find_target(req.ticket)
            if target is None:
                return SendResult(retcode=0, reason="TICKET_NOT_FOUND")
            reason = worker_rules.owner_reason(target.magic, req.magic)
        if reason:
            return SendResult(retcode=0, reason=reason)

        mt5_request, reason = self._build_request(req)
        if reason:
            return SendResult(retcode=0, reason=reason)
        check = self.mt5.order_check(mt5_request)
        if check is None or check.retcode != 0:
            retcode = check.retcode if check is not None else -1
            comment = check.comment if check is not None else str(self.mt5.last_error())
            return SendResult(retcode=retcode, reason="ORDER_CHECK_FAILED", message=comment)
        result = self.mt5.order_send(mt5_request)
        if result is None:
            raise Ambiguous(f"order_send returned None: {self.mt5.last_error()}")
        return SendResult(
            retcode=result.retcode,
            order_ticket=result.order,
            deal_ticket=result.deal,
            price=result.price,
            message=result.comment,
        )

    def _find_target(self, ticket: int) -> Any:
        orders = self.mt5.orders_get(ticket=ticket) or []
        if orders:
            return orders[0]
        positions = self.mt5.positions_get(ticket=ticket) or []
        return positions[0] if positions else None

    def _fresh_price(self, req: OrderRequest, side: Side) -> tuple[float | None, str | None]:
        """Read the tick, check it, and return the price that will be sent."""
        symbol = self._symbol(req.symbol)
        t = self.mt5.symbol_info_tick(req.symbol)
        if t is None:
            return None, worker_rules.REASON_QUOTE_STALE
        limits = worker_rules.QuoteLimits(
            req.max_quote_age_ms, req.max_spread_points, req.server_offset_ms
        )
        reason = worker_rules.quote_reason(
            tick_time_server_ms=int(t.time_msc),
            bid=float(t.bid),
            ask=float(t.ask),
            point=float(symbol.point),
            now_utc_ms=int(time.time() * 1000),
            limits=limits,
        )
        return (float(t.ask) if side is Side.BUY else float(t.bid)), reason

    def _filling(self, symbol: str) -> int:
        mode = int(self._symbol(symbol).filling_mode)
        if mode & 1:
            return int(self.mt5.ORDER_FILLING_FOK)
        if mode & 2:
            return int(self.mt5.ORDER_FILLING_IOC)
        return int(self.mt5.ORDER_FILLING_RETURN)

    def _build_request(self, req: OrderRequest) -> tuple[dict[str, Any], str | None]:
        m = self.mt5
        base = {"magic": req.magic, "comment": req.comment, "deviation": req.deviation_points}
        if req.action is Action.OPEN:
            assert req.side is not None and req.kind is not None
            order_type = _ORDER_TYPE_OF[(req.side, req.kind)]
            if req.kind is OrderKind.MARKET:
                price, reason = self._fresh_price(req, req.side)
                if reason:
                    return {}, reason
                action, filling = m.TRADE_ACTION_DEAL, self._filling(req.symbol)
            else:
                price, action, filling = req.price, m.TRADE_ACTION_PENDING, m.ORDER_FILLING_RETURN
            return {
                **base,
                "action": action,
                "symbol": req.symbol,
                "volume": req.volume,
                "type": order_type,
                "price": price,
                "sl": req.sl,
                "tp": req.tp,
                "type_time": m.ORDER_TIME_GTC,
                "type_filling": filling,
            }, None
        if req.action is Action.CANCEL:
            return {"action": m.TRADE_ACTION_REMOVE, "order": req.ticket}, None
        if req.action is Action.MODIFY:
            orders = m.orders_get(ticket=req.ticket) or []
            if orders:
                order = orders[0]
                return {
                    "action": m.TRADE_ACTION_MODIFY,
                    "order": req.ticket,
                    "price": req.price or order.price_open,
                    "sl": req.sl,
                    "tp": req.tp,
                    "type_time": m.ORDER_TIME_GTC,
                }, None
            return {
                "action": m.TRADE_ACTION_SLTP,
                "position": req.ticket,
                "symbol": req.symbol,
                "sl": req.sl,
                "tp": req.tp,
            }, None
        # CLOSE: opposite deal on the position, at a freshly checked price.
        position = (m.positions_get(ticket=req.ticket) or [None])[0]
        if position is None:
            return {}, "TICKET_NOT_FOUND"
        close_side = Side.SELL if position.type == 0 else Side.BUY
        price, reason = self._fresh_price(req, close_side)
        if reason:
            return {}, reason
        return {
            **base,
            "action": m.TRADE_ACTION_DEAL,
            "position": req.ticket,
            "symbol": position.symbol,
            "volume": position.volume,
            "type": 1 if position.type == 0 else 0,
            "price": price,
            "type_time": m.ORDER_TIME_GTC,
            "type_filling": self._filling(position.symbol),
        }, None


# --- HTTP layer ------------------------------------------------------------------


def make_handler(worker: MT5Worker) -> type[BaseHTTPRequestHandler]:
    token = worker.settings.token.encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "moonie-mt5-worker/0.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # no request bodies in logs
            log.debug("%s %s", self.command, self.path.split("?")[0])

        def _reply(self, status: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            supplied = (self.headers.get("Authorization") or "").removeprefix("Bearer ").encode()
            if hmac.compare_digest(supplied, token):
                return True
            self._reply(401, {"error": "bad token"})
            return False

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"{}") if length else {}

        def _run(self, fn: Callable[[], Any], *, write: bool = False) -> None:
            try:
                self._reply(200, to_wire(worker.call(fn, write=write)))
            except WorkerBusy:
                self._reply(503, {"error": "WORKER_BUSY", "may_have_sent": False})
            except CallFailed as exc:
                self._reply(
                    422, {"error": "MT5_CALL_FAILED", "detail": str(exc), "may_have_sent": False}
                )
            except Unavailable as exc:
                self._reply(
                    503, {"error": "DISCONNECTED", "detail": str(exc), "may_have_sent": False}
                )
            except (Ambiguous, TimeoutError) as exc:
                self._reply(504, {"error": "AMBIGUOUS", "detail": str(exc), "may_have_sent": write})

        def do_GET(self) -> None:
            if not self._authorized():
                return
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            parts = url.path.strip("/").split("/")
            match parts:
                case ["health"]:
                    self._run(worker.health)
                case ["account"]:
                    self._run(worker.account_info)
                case ["symbol", name]:
                    self._run(lambda: worker.symbol_info(name))
                case ["symbol_raw", name]:
                    self._run(lambda: worker.symbol_raw(name))
                case ["tick", name]:
                    self._run(lambda: worker.tick(name))
                case ["snapshot"]:
                    since = int(q["history_from"]) if "history_from" in q else None
                    self._run(lambda: worker.snapshot(since))
                case ["bars", name]:
                    tf, a, b = int(q["timeframe"]), int(q["from"]), int(q["to"])
                    self._run(lambda: worker.bars(name, tf, a, b))
                case ["ticks", name]:
                    a, b = int(q["from"]), int(q["to"])
                    self._run(lambda: worker.ticks(name, a, b))
                case _:
                    self._reply(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._authorized():
                return
            body = self._body()
            match urlparse(self.path).path.strip("/"):
                case "send":
                    request = from_wire(OrderRequest, body)
                    self._run(lambda: worker.send(request), write=True)
                case "check":
                    request = from_wire(OrderRequest, body)
                    self._run(lambda: worker.check(request))
                case "calc_profit":
                    side = Side(body["side"])
                    self._run(
                        lambda: worker.calc_profit(
                            body["symbol"],
                            side,
                            body["volume"],
                            body["price_open"],
                            body["price_close"],
                        )
                    )
                case "calc_margin":
                    side = Side(body["side"])
                    self._run(
                        lambda: worker.calc_margin(
                            body["symbol"], side, body["volume"], body["price"]
                        )
                    )
                case _:
                    self._reply(404, {"error": "not found"})

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mt5_worker")
    parser.add_argument("--terminal", required=True)
    parser.add_argument("--secret-ref", required=True)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--expected-login", required=True, type=int)
    parser.add_argument("--expected-server", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--log-file", type=Path)
    args = parser.parse_args(argv)

    logging.basicConfig(
        filename=args.log_file,
        level=logging.INFO,
        format="%(asctime)sZ %(levelname)s %(message)s",
    )
    logging.Formatter.converter = time.gmtime
    settings = WorkerSettings(
        terminal_path=args.terminal,
        secret_ref=args.secret_ref,
        repo_root=args.repo,
        expected_login=args.expected_login,
        expected_server=args.expected_server,
        port=args.port,
        token=args.token_file.read_text().strip(),
    )
    import MetaTrader5 as mt5  # Windows-only package

    worker = MT5Worker(mt5, settings)
    try:
        worker.start()
    except SystemExit as exc:
        log.error("refusing to start: %s", exc)
        return 3
    server = ThreadingHTTPServer(("127.0.0.1", settings.port), make_handler(worker))
    log.info("listening on 127.0.0.1:%d", settings.port)
    try:
        server.serve_forever()
    finally:
        mt5.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
