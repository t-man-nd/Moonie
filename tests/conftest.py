from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeWorker

from moonie.config import MoonieConfig
from moonie.gateway import Gateway, OpenCommand
from moonie.store import Store
from moonie.worker_api import OrderKind, Side

DEMO1_LOGIN, DEMO2_LOGIN = 10000001, 10000002
SERVER = "XMGlobal-MT5 0"


def config_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "version": 1,
        "risk_profiles": {
            "demo_1pct": {
                "risk_per_trade_pct": 1.0,
                "daily_loss_pct": 3.0,
                "weekly_loss_pct": 6.0,
                "open_risk_pct": 3.0,
                "max_positions": 3,
            }
        },
        "accounts": [
            {
                "account_ref": "demo1",
                "mode": "DEMO",
                "expected_login": DEMO1_LOGIN,
                "expected_server": SERVER,
                "secret_ref": "accounts/demo.json#0",
                "worker_url": "http://127.0.0.1:18801",
                "execution_enabled": True,
                "magic": 26120001,
                "max_lot_per_order": 0.01,
                "risk_profile": "demo_1pct",
            },
            {
                "account_ref": "demo2",
                "mode": "DEMO",
                "expected_login": DEMO2_LOGIN,
                "expected_server": SERVER,
                "secret_ref": "accounts/demo.json#1",
                "worker_url": "http://127.0.0.1:18802",
                "magic": 26120002,
                "max_lot_per_order": 0.01,
                "risk_profile": "demo_1pct",
            },
            {
                "account_ref": "sim",
                "mode": "SANDBOX",
                "magic": 26120099,
                "max_lot_per_order": 0.01,
                "risk_profile": "demo_1pct",
            },
            {
                "account_ref": "live",
                "mode": "LIVE",
                "magic": 26120900,
                "max_lot_per_order": 0.01,
                "risk_profile": "demo_1pct",
            },
        ],
    }
    data.update(overrides)
    return data


@dataclass
class Clock:
    current: datetime

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **delta: float) -> None:
        self.current += timedelta(**delta)


@dataclass
class Env:
    """A running Gateway with Demo 1 + Demo 2 fake workers."""

    config: MoonieConfig
    clock: Clock
    db_path: Path
    store: Store
    demo1: FakeWorker
    demo2: FakeWorker
    gateway: Gateway
    synced: list[bool]

    def restart(self) -> Gateway:
        """Simulate a process restart: new Store and Gateway, same DB and broker."""
        self.store.close()
        self.store = Store(self.db_path)
        self.gateway = self._make_gateway()
        return self.gateway

    def _make_gateway(self) -> Gateway:
        return Gateway(
            self.config,
            self.store,
            {"demo1": self.demo1, "demo2": self.demo2},
            now=self.clock,
            clock_synced=lambda: self.synced[0],
        )


@pytest.fixture
def clock() -> Clock:
    # Wednesday 2026-01-14 10:00 UTC: winter, market open.
    return Clock(datetime(2026, 1, 14, 10, 0, tzinfo=UTC))


@pytest.fixture
def env(tmp_path: Path, clock: Clock) -> Iterator[Env]:
    config = MoonieConfig.model_validate(config_data())
    db_path = tmp_path / "state" / "gateway.sqlite"
    store = Store(db_path)
    demo1 = FakeWorker(login=DEMO1_LOGIN, server=SERVER, now=clock)
    demo2 = FakeWorker(login=DEMO2_LOGIN, server=SERVER, now=clock)
    e = Env(config, clock, db_path, store, demo1, demo2, None, [True])  # type: ignore[arg-type]
    e.gateway = e._make_gateway()
    for ref in ("demo1", "demo2"):
        e.gateway.confirm_build(ref)
        e.gateway.reconcile(ref)
    yield e
    e.store.close()


KeyFactory = Callable[[], str]


@pytest.fixture
def key() -> KeyFactory:
    counter = iter(range(1, 10_000))
    return lambda: f"k{next(counter)}"


def market_buy(key: str, **overrides: Any) -> OpenCommand:
    fields: dict[str, Any] = {
        "account_ref": "demo1",
        "idempotency_key": key,
        "symbol": "GOLD",
        "side": Side.BUY,
        "kind": OrderKind.MARKET,
        "volume": 0.01,
        "sl": 3990.0,  # loss ≈ 10.2 USD at 0.01 lot
        "tp": 4020.0,  # gain ≈ 19.8 USD → net R:R ≈ 1.94
    }
    fields.update(overrides)
    return OpenCommand(**fields)


def far_buy_limit(key: str, **overrides: Any) -> OpenCommand:
    """Pending far from price: never fills, takes no margin (B3)."""
    fields: dict[str, Any] = {
        "account_ref": "demo1",
        "idempotency_key": key,
        "symbol": "GOLD",
        "side": Side.BUY,
        "kind": OrderKind.LIMIT,
        "volume": 0.01,
        "price": 3900.0,
        "sl": 3890.0,
        "tp": 3930.0,
    }
    fields.update(overrides)
    return OpenCommand(**fields)
