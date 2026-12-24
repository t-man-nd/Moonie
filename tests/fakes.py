"""In-memory MT5 worker for tests (fixture results, not broker evidence).

It applies the same `worker_rules` as the real worker will, keeps orders,
positions and history, and can inject failures:

- `fail_next_send = "timeout_after"`: the order is placed, then WorkerTimeout
  (the case where the Gateway dies or times out after MT5 accepted).
- `fail_next_send = "timeout_before"`: WorkerTimeout, nothing placed.
- `fail_next_send = "refused"`: connection refused, nothing placed.
- `reject_retcode`: the broker rejects with this retcode.
"""

import itertools
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from moonie import worker_rules
from moonie.timeconv import expected_server_offset
from moonie.worker_api import (
    RETCODE_DONE,
    RETCODE_PLACED,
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
    WorkerError,
    WorkerHealth,
    WorkerTimeout,
)

GOLD = SymbolSpec(
    name="GOLD",
    digits=2,
    point=0.01,
    contract_size=100.0,
    volume_min=0.01,
    volume_max=50.0,
    volume_step=0.01,
    stops_level=0,
    freeze_level=0,
)


def server_ms(at_utc: datetime) -> int:
    """MT5-style server epoch ms for a UTC instant (NY+7 rule)."""
    return int((at_utc + expected_server_offset(at_utc)).timestamp() * 1000)


@dataclass
class FakeWorker:
    login: int
    server: str
    now: Callable[[], datetime]
    equity: float = 10_000.0
    leverage: int = 100
    connected: bool = True
    trade_allowed: bool = True
    terminal_build: int = 5000
    busy: bool = False
    specs: dict[str, SymbolSpec] = field(default_factory=lambda: {"GOLD": GOLD})
    bid: float = 4000.00
    ask: float = 4000.20
    tick_age_ms: int = 0
    fail_next_send: str | None = None
    reject_retcode: int | None = None
    orders: list[BrokerOrder] = field(default_factory=list)
    positions: list[BrokerPosition] = field(default_factory=list)
    history: list[BrokerOrder] = field(default_factory=list)
    requests_received: list[OrderRequest] = field(default_factory=list)
    requests_to_mt5: list[OrderRequest] = field(default_factory=list)
    _tickets: "itertools.count[int]" = field(default_factory=lambda: itertools.count(1001))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # --- reads ---------------------------------------------------------------

    def _check_up(self) -> None:
        if not self.connected:
            raise WorkerError("worker disconnected", may_have_sent=False)

    def health(self) -> WorkerHealth:
        self._check_up()
        return WorkerHealth(
            connected=True,
            trade_allowed=self.trade_allowed,
            terminal_build=self.terminal_build,
            busy=self.busy,
        )

    def account_info(self) -> AccountInfo:
        self._check_up()
        used = sum(
            p.volume * self.specs[p.symbol].contract_size * p.price_open / self.leverage
            for p in self.positions
        )
        return AccountInfo(
            login=self.login,
            server=self.server,
            currency="USD",
            balance=self.equity,
            equity=self.equity,
            margin_free=self.equity - used,
            leverage=self.leverage,
        )

    def symbol_info(self, symbol: str) -> SymbolSpec:
        self._check_up()
        return self.specs[symbol]

    def tick(self, symbol: str) -> Tick:
        self._check_up()
        return Tick(time_msc=server_ms(self.now()) - self.tick_age_ms, bid=self.bid, ask=self.ask)

    def calc_profit(
        self, symbol: str, side: Side, volume: float, price_open: float, price_close: float
    ) -> float:
        sign = 1 if side is Side.BUY else -1
        return sign * (price_close - price_open) * volume * self.specs[symbol].contract_size

    def calc_margin(self, symbol: str, side: Side, volume: float, price: float) -> float:
        return volume * self.specs[symbol].contract_size * price / self.leverage

    def snapshot(self, history_from_server_s: int | None = None) -> BrokerSnapshot:
        self._check_up()
        history = list(self.history) if history_from_server_s is not None else []
        return BrokerSnapshot(list(self.orders), list(self.positions), history)

    # --- writes --------------------------------------------------------------

    def send(self, request: OrderRequest) -> SendResult:
        with self._lock:
            self.requests_received.append(request)
            self._check_up()
            failure, self.fail_next_send = self.fail_next_send, None
            if failure == "refused":
                raise WorkerError("connection refused", may_have_sent=False)
            if failure == "timeout_before":
                raise WorkerTimeout()
            reason = self._worker_checks(request)
            if reason is not None:
                return SendResult(retcode=0, reason=reason)
            self.requests_to_mt5.append(request)
            if self.reject_retcode is not None:
                return SendResult(retcode=self.reject_retcode, message="rejected")
            result = self._apply(request)
            if failure == "timeout_after":
                raise WorkerTimeout()
            return result

    def _worker_checks(self, req: OrderRequest) -> str | None:
        """Same order as docs/structure/03: account, owner/lot, quote."""
        reason = worker_rules.account_reason(
            self.login, self.server, req.expected_login, req.expected_server
        )
        if reason:
            return reason
        if req.action is Action.OPEN:
            reason = worker_rules.lot_reason(req.volume, req.max_lot)
        else:
            target = self._order(req.ticket) or self._position(req.ticket)
            if target is None:
                return "TICKET_NOT_FOUND"
            reason = worker_rules.owner_reason(target.magic, req.magic)
        if reason:
            return reason
        needs_quote = req.action is Action.CLOSE or (
            req.action is Action.OPEN and req.kind is OrderKind.MARKET
        )
        if needs_quote:
            tick = self.tick(req.symbol)
            limits = worker_rules.QuoteLimits(
                req.max_quote_age_ms, req.max_spread_points, req.server_offset_ms
            )
            return worker_rules.quote_reason(
                tick_time_server_ms=tick.time_msc,
                bid=tick.bid,
                ask=tick.ask,
                point=self.specs[req.symbol].point,
                now_utc_ms=int(self.now().timestamp() * 1000),
                limits=limits,
            )
        return None

    def _apply(self, req: OrderRequest) -> SendResult:
        if req.action is Action.OPEN:
            assert req.side is not None and req.kind is not None
            ticket = next(self._tickets)
            if req.kind is OrderKind.MARKET:
                price = self.ask if req.side is Side.BUY else self.bid
                self.positions.append(
                    BrokerPosition(
                        ticket=ticket,
                        identifier=ticket,
                        symbol=req.symbol,
                        magic=req.magic,
                        comment=req.comment,
                        side=req.side,
                        volume=req.volume,
                        price_open=price,
                        sl=req.sl,
                        tp=req.tp,
                    )
                )
                return SendResult(
                    RETCODE_DONE, order_ticket=ticket, deal_ticket=ticket, price=price
                )
            self.orders.append(
                BrokerOrder(
                    ticket=ticket,
                    symbol=req.symbol,
                    magic=req.magic,
                    comment=req.comment,
                    side=req.side,
                    kind=req.kind,
                    volume=req.volume,
                    price=req.price,
                    sl=req.sl,
                    tp=req.tp,
                )
            )
            return SendResult(RETCODE_PLACED, order_ticket=ticket)
        if req.action is Action.MODIFY:
            order = self._order(req.ticket)
            if order is not None:
                new = replace(order, sl=req.sl, tp=req.tp, price=req.price or order.price)
                self.orders = [new if o.ticket == order.ticket else o for o in self.orders]
            else:
                pos = self._position(req.ticket)
                assert pos is not None
                new_pos = replace(pos, sl=req.sl, tp=req.tp)
                self.positions = [new_pos if p.ticket == pos.ticket else p for p in self.positions]
            return SendResult(RETCODE_DONE, order_ticket=req.ticket)
        if req.action is Action.CANCEL:
            order = self._order(req.ticket)
            assert order is not None
            self.orders.remove(order)
            self.history.append(replace(order, state="CANCELED"))
            return SendResult(RETCODE_DONE, order_ticket=req.ticket)
        pos = self._position(req.ticket)
        assert pos is not None
        self.positions.remove(pos)
        return SendResult(RETCODE_DONE, order_ticket=req.ticket)

    # --- helpers for tests -----------------------------------------------------

    def _order(self, ticket: int) -> BrokerOrder | None:
        return next((o for o in self.orders if o.ticket == ticket), None)

    def _position(self, ticket: int) -> BrokerPosition | None:
        return next((p for p in self.positions if ticket in (p.ticket, p.identifier)), None)

    def fill_pending(self, ticket: int) -> None:
        order = self._order(ticket)
        assert order is not None
        self.orders.remove(order)
        self.history.append(replace(order, state="FILLED", position_id=ticket))
        self.positions.append(
            BrokerPosition(
                ticket=ticket,
                identifier=ticket,
                symbol=order.symbol,
                magic=order.magic,
                comment=order.comment,
                side=order.side,
                volume=order.volume,
                price_open=order.price,
                sl=order.sl,
                tp=order.tp,
            )
        )

    def host_opens_position(self, symbol: str) -> int:
        """A manual Host position: magic 0."""
        self.specs.setdefault(symbol, GOLD)
        ticket = next(self._tickets)
        self.positions.append(
            BrokerPosition(
                ticket=ticket,
                identifier=ticket,
                symbol=symbol,
                magic=0,
                comment="",
                side=Side.BUY,
                volume=0.01,
                price_open=self.ask,
                sl=0.0,
                tp=0.0,
            )
        )
        return ticket

    def host_places_pending(self, symbol: str = "GOLD") -> int:
        """A manual Host order: magic 0."""
        ticket = next(self._tickets)
        self.orders.append(
            BrokerOrder(
                ticket=ticket,
                symbol=symbol,
                magic=0,
                comment="",
                side=Side.BUY,
                kind=OrderKind.LIMIT,
                volume=0.01,
                price=3000.0,
                sl=2990.0,
                tp=3100.0,
            )
        )
        return ticket
