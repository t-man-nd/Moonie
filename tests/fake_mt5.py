"""A stand-in for the `MetaTrader5` package, enough to drive MT5Worker on Linux.

Records the thread id of every call so tests can prove the worker uses a
single MT5 thread.
"""

import itertools
import threading
import time
from collections import namedtuple
from typing import Any

Account = namedtuple(
    "Account",
    "login server currency balance equity margin_free leverage trade_expert trade_mode",
)
Terminal = namedtuple("Terminal", "build connected trade_allowed path")
Symbol = namedtuple(
    "Symbol",
    "name digits point trade_contract_size volume_min volume_max volume_step "
    "trade_stops_level trade_freeze_level filling_mode",
)
TickT = namedtuple("TickT", "time_msc bid ask")
Order = namedtuple(
    "Order",
    "ticket symbol magic comment type state volume_initial volume_current price_open sl tp "
    "position_id",
)
Position = namedtuple(
    "Position", "ticket identifier symbol magic comment type volume price_open sl tp"
)
CheckResult = namedtuple("CheckResult", "retcode comment")
SendResultT = namedtuple("SendResultT", "retcode order deal price comment")


class FakeMT5:
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_PENDING = 5
    TRADE_ACTION_SLTP = 6
    TRADE_ACTION_MODIFY = 7
    TRADE_ACTION_REMOVE = 8
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    ORDER_TIME_GTC = 0
    COPY_TICKS_ALL = -1

    def __init__(self, login: int, server: str, server_offset_s: int = 7200) -> None:
        self.login, self.server = login, server
        self.offset_s = server_offset_s
        self.connected = True
        self.trade_allowed = True
        self.bid, self.ask, self.tick_age_ms = 4000.0, 4000.2, 0
        self.orders: list[Order] = []
        self.positions: list[Position] = []
        self.history: list[Order] = []
        self.sent: list[dict[str, Any]] = []
        self.send_delay_s = 0.0
        self.thread_ids: set[int] = set()
        self.calls: list[str] = []
        self.initialize_kwargs: dict[str, Any] = {}
        self.initialize_calls: list[dict[str, Any]] = []
        self.logins = 0
        self._tickets = itertools.count(5001)

    def _rec(self, name: str) -> None:
        self.thread_ids.add(threading.get_ident())
        self.calls.append(name)

    def initialize(self, **kwargs: Any) -> bool:
        self._rec("initialize")
        self.initialize_kwargs = kwargs
        self.initialize_calls.append(kwargs)
        if self.connected and "login" in kwargs:
            self.login, self.server = kwargs["login"], kwargs["server"]
            self.logins += 1
        return self.connected

    def shutdown(self) -> None:
        self._rec("shutdown")

    def last_error(self) -> tuple[int, str]:
        return (1, "Success")

    def account_info(self) -> Account:
        self._rec("account_info")
        return Account(self.login, self.server, "USD", 10_000.0, 10_000.0, 9_000.0, 100, True, 0)

    def terminal_info(self) -> Terminal | None:
        self._rec("terminal_info")
        if not self.connected:
            return None
        return Terminal(6416, True, self.trade_allowed, "C:\\MT5\\demo1")

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        self._rec("symbol_select")
        return True

    def symbol_info(self, symbol: str) -> Symbol:
        self._rec("symbol_info")
        return Symbol(symbol, 2, 0.01, 100.0, 0.01, 50.0, 0.01, 0, 0, 1)

    def symbol_info_tick(self, symbol: str) -> TickT:
        self._rec("symbol_info_tick")
        server_ms = int((time.time() + self.offset_s) * 1000) - self.tick_age_ms
        return TickT(server_ms, self.bid, self.ask)

    def order_calc_profit(self, t: int, s: str, v: float, a: float, b: float) -> float:
        self._rec("order_calc_profit")
        return (b - a) * v * 100 * (1 if t == 0 else -1)

    def order_calc_margin(self, t: int, s: str, v: float, p: float) -> float:
        self._rec("order_calc_margin")
        return v * 100 * p / 100

    def orders_get(self, ticket: int | None = None) -> tuple[Order, ...]:
        self._rec("orders_get")
        return tuple(o for o in self.orders if ticket is None or o.ticket == ticket)

    def positions_get(self, ticket: int | None = None) -> tuple[Position, ...]:
        self._rec("positions_get")
        return tuple(p for p in self.positions if ticket is None or p.ticket == ticket)

    def history_orders_get(self, a: int, b: int) -> tuple[Order, ...]:
        self._rec("history_orders_get")
        return tuple(self.history)

    def order_check(self, request: dict[str, Any]) -> CheckResult:
        self._rec("order_check")
        return CheckResult(0, "Done")

    def order_send(self, request: dict[str, Any]) -> SendResultT:
        self._rec("order_send")
        time.sleep(self.send_delay_s)
        self.sent.append(request)
        action = request["action"]
        if action == self.TRADE_ACTION_PENDING:
            ticket = next(self._tickets)
            self.orders.append(
                Order(
                    ticket,
                    request["symbol"],
                    request["magic"],
                    request["comment"],
                    request["type"],
                    1,
                    request["volume"],
                    request["volume"],
                    request["price"],
                    request["sl"],
                    request["tp"],
                    0,
                )
            )
            return SendResultT(10008, ticket, 0, request["price"], "placed")
        if action == self.TRADE_ACTION_DEAL and "position" not in request:
            ticket = next(self._tickets)
            self.positions.append(
                Position(
                    ticket,
                    ticket,
                    request["symbol"],
                    request["magic"],
                    request["comment"],
                    request["type"],
                    request["volume"],
                    request["price"],
                    request["sl"],
                    request["tp"],
                )
            )
            return SendResultT(10009, ticket, ticket, request["price"], "done")
        if action == self.TRADE_ACTION_REMOVE:
            order = next(o for o in self.orders if o.ticket == request["order"])
            self.orders.remove(order)
            self.history.append(order._replace(state=2))
            return SendResultT(10009, order.ticket, 0, 0.0, "done")
        if action == self.TRADE_ACTION_MODIFY:
            self.orders = [
                o._replace(sl=request["sl"], tp=request["tp"], price_open=request["price"])
                if o.ticket == request["order"]
                else o
                for o in self.orders
            ]
            return SendResultT(10009, request["order"], 0, 0.0, "done")
        if action == self.TRADE_ACTION_SLTP:
            self.positions = [
                p._replace(sl=request["sl"], tp=request["tp"])
                if p.ticket == request["position"]
                else p
                for p in self.positions
            ]
            return SendResultT(10009, request["position"], 0, 0.0, "done")
        self.positions = [p for p in self.positions if p.ticket != request["position"]]
        return SendResultT(10009, request["position"], 0, request["price"], "done")
