"""Contract between the Gateway (Linux) and an mt5_worker (Wine).

The Gateway only talks to a worker through `Worker`. Tests use FakeWorker;
step 3 adds an HTTP client for the real worker. Field names follow the
`MetaTrader5` package where one exists.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderKind(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class Action(StrEnum):
    OPEN = "OPEN"
    MODIFY = "MODIFY"
    CANCEL = "CANCEL"
    CLOSE = "CLOSE"


# MT5 retcodes the Gateway needs to recognise.
RETCODE_PLACED = 10008
RETCODE_DONE = 10009
RETCODE_DONE_PARTIAL = 10010
RETCODES_OK = frozenset({RETCODE_PLACED, RETCODE_DONE, RETCODE_DONE_PARTIAL})


class WorkerError(Exception):
    """The worker could not be reached or answered with an error.

    `may_have_sent` is True when the request might have reached MT5; the
    Gateway must then treat the outcome as UNKNOWN.
    """

    def __init__(self, message: str, *, may_have_sent: bool) -> None:
        super().__init__(message)
        self.may_have_sent = may_have_sent


class WorkerTimeout(WorkerError):
    def __init__(self, message: str = "worker timeout") -> None:
        super().__init__(message, may_have_sent=True)


@dataclass(frozen=True)
class WorkerHealth:
    connected: bool
    trade_allowed: bool  # terminal_info().trade_allowed and account_info().trade_expert
    terminal_build: int
    busy: bool = False


@dataclass(frozen=True)
class AccountInfo:
    login: int
    server: str
    currency: str
    balance: float
    equity: float
    margin_free: float
    leverage: int


@dataclass(frozen=True)
class SymbolSpec:
    name: str
    digits: int
    point: float
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level: int  # points
    freeze_level: int  # points


@dataclass(frozen=True)
class Tick:
    time_msc: int  # server epoch, milliseconds
    bid: float
    ask: float


@dataclass(frozen=True)
class BrokerOrder:
    """A pending order, active or from history."""

    ticket: int
    symbol: str
    magic: int
    comment: str
    side: Side
    kind: OrderKind
    volume: float
    price: float
    sl: float
    tp: float
    state: str = "PLACED"  # PLACED, FILLED, CANCELED, REJECTED, EXPIRED, ...
    position_id: int = 0  # set once filled


@dataclass(frozen=True)
class BrokerPosition:
    ticket: int
    identifier: int  # ticket of the order that opened it
    symbol: str
    magic: int
    comment: str
    side: Side
    volume: float
    price_open: float
    sl: float
    tp: float


@dataclass(frozen=True)
class OrderRequest:
    """One write command, with everything the worker re-checks itself."""

    action: Action
    expected_login: int
    expected_server: str
    magic: int
    symbol: str
    comment: str = ""
    side: Side | None = None
    kind: OrderKind | None = None
    volume: float = 0.0
    price: float = 0.0  # pending price; ignored for MARKET (worker uses the fresh tick)
    sl: float = 0.0
    tp: float = 0.0
    ticket: int = 0  # for MODIFY / CANCEL / CLOSE
    max_lot: float = 0.0
    max_quote_age_ms: int = 0
    max_spread_points: int = 0
    deviation_points: int = 0
    server_offset_ms: int = 0


@dataclass(frozen=True)
class SendResult:
    retcode: int
    order_ticket: int = 0
    deal_ticket: int = 0
    price: float = 0.0
    reason: str | None = None  # worker-side block (QUOTE_STALE, NOT_OWNER, ...)
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.reason is None and self.retcode in RETCODES_OK


@dataclass(frozen=True)
class BrokerSnapshot:
    orders: list[BrokerOrder] = field(default_factory=list)
    positions: list[BrokerPosition] = field(default_factory=list)
    history_orders: list[BrokerOrder] = field(default_factory=list)


class Worker(Protocol):
    def health(self) -> WorkerHealth: ...
    def account_info(self) -> AccountInfo: ...
    def symbol_info(self, symbol: str) -> SymbolSpec: ...
    def tick(self, symbol: str) -> Tick: ...
    def calc_profit(
        self, symbol: str, side: Side, volume: float, price_open: float, price_close: float
    ) -> float: ...
    def calc_margin(self, symbol: str, side: Side, volume: float, price: float) -> float: ...
    def snapshot(self, history_from_server_s: int | None = None) -> BrokerSnapshot:
        """Active orders/positions; history orders too when a start is given."""
        ...

    def send(self, request: OrderRequest) -> SendResult: ...
