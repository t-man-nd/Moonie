"""MT5Worker on Linux with a fake MetaTrader5 module (fixture results).

Covers: identity check at startup (T01), live.json refused (T17), single MT5
thread and write priority (B4), worker-side checks (B5, B9, C2), and the
real HTTP path Gateway → HttpWorker → MT5Worker.
"""

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import DEMO1_LOGIN, SERVER, config_data
from fake_mt5 import FakeMT5, Position

from moonie import mt5_worker
from moonie.config import MoonieConfig
from moonie.gateway import Gateway, OpenCommand
from moonie.http_worker import HttpWorker
from moonie.mt5_worker import MT5Worker, WorkerBusy, WorkerSettings, make_handler
from moonie.secret_ref import SecretRefError
from moonie.store import Store
from moonie.worker_api import Action, OrderKind, OrderRequest, Side, WorkerError

TOKEN = "worker-token"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    accounts = tmp_path / "accounts"
    accounts.mkdir()
    entries = [{"id": "d1", "server": SERVER, "mt_id": str(DEMO1_LOGIN), "password": "pw"}]
    (accounts / "demo.json").write_text(json.dumps(entries))
    (accounts / "live.json").write_text("must never be read")
    return tmp_path


def settings(repo: Path, **overrides: object) -> WorkerSettings:
    values: dict[str, object] = {
        "terminal_path": r"C:\MT5\demo1\terminal64.exe",
        "secret_ref": "accounts/demo.json#0",
        "repo_root": repo,
        "expected_login": DEMO1_LOGIN,
        "expected_server": SERVER,
        "port": 0,
        "token": TOKEN,
    }
    values.update(overrides)
    return WorkerSettings(**values)  # type: ignore[arg-type]


def request(**overrides: object) -> OrderRequest:
    values: dict[str, object] = {
        "action": Action.OPEN,
        "expected_login": DEMO1_LOGIN,
        "expected_server": SERVER,
        "magic": 26120001,
        "symbol": "GOLD",
        "comment": "mn:TEST",
        "side": Side.BUY,
        "kind": OrderKind.MARKET,
        "volume": 0.01,
        "sl": 3990.0,
        "tp": 4020.0,
        "max_lot": 0.01,
        "max_quote_age_ms": 10_000,
        "max_spread_points": 100,
        "server_offset_ms": 7_200_000,
    }
    values.update(overrides)
    return OrderRequest(**values)  # type: ignore[arg-type]


def test_t17_live_json_refused_before_open(repo: Path) -> None:
    with pytest.raises(SecretRefError):
        MT5Worker(FakeMT5(DEMO1_LOGIN, SERVER), settings(repo, secret_ref="accounts/live.json#0"))


def test_t01_refuses_to_start_on_wrong_account(repo: Path) -> None:
    """Configured login differs from the secret's login: refuse before any MT5 call."""
    mt5 = FakeMT5(DEMO1_LOGIN, SERVER)
    with pytest.raises(SystemExit, match="ACCOUNT_MISMATCH"):
        MT5Worker(mt5, settings(repo, expected_login=99)).start()
    assert mt5.initialize_calls == []


def test_t01_refuses_when_login_lands_on_another_server(repo: Path) -> None:
    worker = MT5Worker(FakeMT5(DEMO1_LOGIN, SERVER), settings(repo, expected_server="Other-1"))
    with pytest.raises(SystemExit, match="ACCOUNT_MISMATCH"):
        worker.start()


def test_attaches_without_login_when_terminal_is_on_the_account(repo: Path) -> None:
    """A re-login can switch AlgoTrading off in MT5, so it is avoided."""
    mt5 = FakeMT5(DEMO1_LOGIN, SERVER)
    MT5Worker(mt5, settings(repo)).start()
    assert mt5.logins == 0 and "password" not in mt5.initialize_calls[0]
    assert mt5.initialize_kwargs["portable"] is True
    assert mt5.initialize_kwargs["path"].endswith("demo1\\terminal64.exe")


def test_logs_in_from_secret_when_terminal_is_on_another_account(repo: Path) -> None:
    mt5 = FakeMT5(99, SERVER)
    MT5Worker(mt5, settings(repo)).start()
    assert mt5.logins == 1 and mt5.initialize_kwargs["login"] == DEMO1_LOGIN


def test_b4_all_mt5_calls_on_one_thread(repo: Path) -> None:
    mt5 = FakeMT5(DEMO1_LOGIN, SERVER)
    worker = MT5Worker(mt5, settings(repo))
    worker.start()
    threads = [
        threading.Thread(target=lambda: worker.call(lambda: worker.tick("GOLD"))) for _ in range(20)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert mt5.thread_ids == {worker.mt5_thread_id}


def test_b4_writes_jump_ahead_of_reads(repo: Path) -> None:
    worker = MT5Worker(FakeMT5(DEMO1_LOGIN, SERVER), settings(repo))
    worker.start()
    gate, order = threading.Event(), []
    blocker = threading.Thread(target=lambda: worker.call(gate.wait))
    blocker.start()
    time.sleep(0.05)
    callers = [
        threading.Thread(target=lambda i=i: worker.call(lambda: order.append(f"read{i}")))
        for i in range(3)
    ]
    for c in callers:
        c.start()
    time.sleep(0.05)
    writer = threading.Thread(target=lambda: worker.call(lambda: order.append("write"), write=True))
    writer.start()
    time.sleep(0.05)
    gate.set()
    for t in [blocker, writer, *callers]:
        t.join()
    assert order[0] == "write"


def test_b4_bounded_queue_reports_busy(repo: Path) -> None:
    worker = MT5Worker(FakeMT5(DEMO1_LOGIN, SERVER), settings(repo))
    worker.start()
    gate = threading.Event()
    threading.Thread(target=lambda: worker.call(gate.wait), daemon=True).start()
    time.sleep(0.05)
    for _ in range(mt5_worker.QUEUE_MAX):
        threading.Thread(target=lambda: worker.call(lambda: None), daemon=True).start()
    time.sleep(0.1)
    with pytest.raises(WorkerBusy):
        worker.call(lambda: None)
    gate.set()


def test_worker_checks_before_order_send(repo: Path) -> None:
    mt5 = FakeMT5(DEMO1_LOGIN, SERVER)
    worker = MT5Worker(mt5, settings(repo))
    worker.start()
    assert worker.send(request(volume=0.02)).reason == "LOT_ABOVE_CAP"
    mt5.tick_age_ms = 20_000
    assert worker.send(request()).reason == "QUOTE_STALE"
    mt5.tick_age_ms = 0
    assert worker.send(request(expected_login=1)).reason == "ACCOUNT_MISMATCH"
    mt5.positions.append(Position(77, 77, "GOLD", 0, "", 0, 0.01, 4000.0, 0.0, 0.0))
    host_close = request(action=Action.CLOSE, ticket=77)
    assert worker.send(host_close).reason == "NOT_OWNER"
    assert mt5.sent == []  # nothing reached order_send
    ok = worker.send(request())
    assert ok.ok and mt5.sent[0]["price"] == mt5.ask


def test_cancel_skips_quote_check(repo: Path) -> None:
    mt5 = FakeMT5(DEMO1_LOGIN, SERVER)
    worker = MT5Worker(mt5, settings(repo))
    worker.start()
    placed = worker.send(request(kind=OrderKind.LIMIT, price=3900.0, sl=3890.0, tp=3930.0))
    mt5.tick_age_ms = 600_000
    result = worker.send(request(action=Action.CANCEL, ticket=placed.order_ticket))
    assert result.ok and mt5.orders == []


# --- end to end over real HTTP ------------------------------------------------------


@dataclass
class Running:
    mt5: FakeMT5
    worker: MT5Worker
    client: HttpWorker
    gateway: Gateway


@pytest.fixture
def running(repo: Path, tmp_path: Path) -> Iterator[Running]:
    mt5 = FakeMT5(DEMO1_LOGIN, SERVER)
    worker = MT5Worker(mt5, settings(repo))
    worker.start()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(worker))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    client = HttpWorker(url, TOKEN, timeout_s=2.0)
    config = MoonieConfig.model_validate(config_data())
    gateway = Gateway(
        config,
        Store(tmp_path / "gw.sqlite"),
        {"demo1": client},
        now=lambda: datetime.now(UTC),
        clock_synced=lambda: True,
    )
    gateway.confirm_build("demo1")
    gateway.reconcile("demo1")
    yield Running(mt5, worker, client, gateway)
    server.shutdown()
    client.close()


def pending(key: str) -> OpenCommand:
    return OpenCommand(
        "demo1", key, "GOLD", Side.BUY, OrderKind.LIMIT, 0.01, sl=3890.0, tp=3930.0, price=3900.0
    )


def test_e2e_pending_lifecycle_over_http(running: Running) -> None:
    placed = running.gateway.submit(pending("k1"))
    assert placed.state == "ACCEPTED", placed
    assert running.mt5.orders[0].comment.startswith("mn:")
    assert running.gateway.health("demo1")["identity_ok"] is True
    cancelled = running.gateway.cancel("demo1", "k2", placed.broker_ticket or 0)
    assert cancelled.state == "ACCEPTED" and running.mt5.orders == []


def test_e2e_market_and_close_over_http(running: Running) -> None:
    command = OpenCommand("demo1", "k1", "GOLD", Side.BUY, OrderKind.MARKET, 0.01, 3990.0, 4020.0)
    opened = running.gateway.submit(command)
    assert opened.state == "ACCEPTED", opened
    closed = running.gateway.close("demo1", "k2", opened.broker_ticket or 0)
    assert closed.state == "ACCEPTED" and running.mt5.positions == []


def test_e2e_send_timeout_becomes_unknown_then_reconciles(running: Running) -> None:
    running.mt5.send_delay_s = 3.0  # longer than the 2 s client timeout
    first = running.gateway.submit(pending("k1"))
    assert first.state == "UNKNOWN"
    time.sleep(1.5)  # the order lands at the broker after the timeout
    report = running.gateway.reconcile("demo1")
    assert first.intent_id in report.resolved
    assert len(running.mt5.sent) == 1


def test_e2e_bad_token_is_rejected(running: Running) -> None:
    url = str(running.client._client.base_url)
    with pytest.raises(WorkerError) as info:
        HttpWorker(url, "wrong", timeout_s=2.0).health()
    assert info.value.may_have_sent is False


def test_e2e_worker_down_blocks(running: Running) -> None:
    down = HttpWorker("http://127.0.0.1:9", TOKEN, timeout_s=0.5)
    with pytest.raises(WorkerError) as info:
        down.send(request())
    assert info.value.may_have_sent is False


def test_order_check_is_read_only(running: Running) -> None:
    """T11 sample: order_check runs even on a stale quote and never sends."""
    running.mt5.tick_age_ms = 600_000
    result = running.client.check(request())
    assert result["retcode"] == 0 and "comment" not in result["request"]
    assert running.client.check(request(volume=0.02)) == {"reason": "LOT_ABOVE_CAP"}
    assert running.mt5.sent == [] and "order_send" not in running.mt5.calls
