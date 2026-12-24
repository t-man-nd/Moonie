"""Who may write, and when (T01, T02, B7, plan §2.5–2.6). Fixture results."""

from datetime import timedelta

from conftest import Env, KeyFactory, far_buy_limit, market_buy
from fakes import server_ms

from moonie.gateway import OffsetStatus
from moonie.reasons import Reason


def assert_blocked(env: Env, result_reason: str | None, expected: Reason) -> None:
    assert result_reason == expected
    assert env.demo1.requests_received == []  # nothing reached the worker


def test_happy_path_market_buy(env: Env, key: KeyFactory) -> None:
    result = env.gateway.submit(market_buy(key()))
    assert result.state == "ACCEPTED", result
    assert result.broker_ticket is not None
    assert len(env.demo1.positions) == 1
    assert env.demo1.positions[0].comment.startswith("mn:")
    assert env.demo1.positions[0].magic == 26120001


def test_t01_wrong_login_blocks_everything(env: Env, key: KeyFactory) -> None:
    env.demo1.login = 99999999
    assert_blocked(env, env.gateway.submit(market_buy(key())).reason, Reason.ACCOUNT_MISMATCH)
    assert_blocked(env, env.gateway.cancel("demo1", key(), 1001).reason, Reason.ACCOUNT_MISMATCH)


def test_t01_wrong_server_blocks(env: Env, key: KeyFactory) -> None:
    env.demo1.server = "XMGlobal-MT5 9"
    assert_blocked(env, env.gateway.submit(market_buy(key())).reason, Reason.ACCOUNT_MISMATCH)


def test_t02_live_sandbox_demo2_cannot_send(env: Env, key: KeyFactory) -> None:
    for ref, reason in (
        ("live", Reason.LIVE_BLOCKED),
        ("sim", Reason.SANDBOX_NO_BROKER),
        ("demo2", Reason.EXECUTION_DISABLED),
        ("nobody", Reason.UNKNOWN_ACCOUNT),
    ):
        result = env.gateway.submit(market_buy(key(), account_ref=ref))
        assert result.reason == reason, ref
        assert result.intent_id is None
    assert env.demo1.requests_received == [] and env.demo2.requests_received == []


def test_b7_algotrading_off_is_read_only(env: Env, key: KeyFactory) -> None:
    env.demo1.trade_allowed = False
    result = env.gateway.submit(market_buy(key()))
    assert_blocked(env, result.reason, Reason.TERMINAL_TRADE_DISABLED)
    assert env.gateway.health("demo1")["trade_allowed"] is False


def test_b7_new_build_is_read_only_until_confirmed(env: Env, key: KeyFactory) -> None:
    env.demo1.terminal_build = 5001
    assert_blocked(
        env, env.gateway.submit(market_buy(key())).reason, Reason.TERMINAL_BUILD_UNCONFIRMED
    )
    assert env.gateway.confirm_build("demo1") == 5001
    assert env.gateway.submit(market_buy(key())).state == "ACCEPTED"


def test_disconnected_worker_blocks(env: Env, key: KeyFactory) -> None:
    env.demo1.connected = False
    assert env.gateway.submit(market_buy(key())).reason == Reason.DISCONNECTED


def test_busy_worker_blocks(env: Env, key: KeyFactory) -> None:
    env.demo1.busy = True
    assert_blocked(env, env.gateway.submit(market_buy(key())).reason, Reason.WORKER_BUSY)


def test_startup_lock_until_reconcile(env: Env, key: KeyFactory) -> None:
    gateway = env.restart()
    assert_blocked(env, gateway.submit(market_buy(key())).reason, Reason.STARTUP_LOCKED)
    gateway.reconcile("demo1")
    assert gateway.submit(market_buy(key())).state == "ACCEPTED"


def test_clock_unsynced_blocks_new_orders(env: Env, key: KeyFactory) -> None:
    env.synced[0] = False
    assert_blocked(env, env.gateway.submit(market_buy(key())).reason, Reason.CLOCK_UNSYNCED)


def test_time_offset_mismatch_blocks_new_orders(env: Env, key: KeyFactory) -> None:
    assert env.gateway.check_time_offset("demo1", "GOLD") is OffsetStatus.OK
    # Broker runs one hour ahead of the NY+7 rule.
    env.demo1.tick_age_ms = -3_600_000
    assert env.gateway.check_time_offset("demo1", "GOLD") is OffsetStatus.MISMATCH
    assert_blocked(env, env.gateway.submit(market_buy(key())).reason, Reason.TIME_OFFSET_MISMATCH)


def test_time_offset_unmeasured_when_tick_is_not_fresh(env: Env) -> None:
    env.demo1.tick_age_ms = 30 * 60 * 1000  # 30 min old: market likely closed
    assert env.gateway.check_time_offset("demo1", "GOLD") is OffsetStatus.UNMEASURED


def test_t03_stale_quote_blocked_in_worker(env: Env, key: KeyFactory) -> None:
    env.demo1.tick_age_ms = 10_001
    result = env.gateway.submit(market_buy(key()))
    assert result.state == "REJECTED" and result.reason == "QUOTE_STALE"
    assert env.demo1.requests_to_mt5 == []  # blocked before order_send


def test_t03_wide_spread_blocked_in_worker(env: Env, key: KeyFactory) -> None:
    env.demo1.ask = env.demo1.bid + 2.0  # 200 points > 100
    result = env.gateway.submit(market_buy(key(), sl=3980.0, tp=4040.0))
    assert result.reason == "SPREAD_TOO_WIDE"
    assert env.demo1.requests_to_mt5 == []


def test_t03_cancel_still_sent_with_stale_quote(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    env.demo1.tick_age_ms = 60_000
    assert placed.broker_ticket is not None
    result = env.gateway.cancel("demo1", key(), placed.broker_ticket)
    assert result.state == "ACCEPTED"
    assert env.demo1.orders == []


def test_server_offset_sent_to_worker_follows_dst(env: Env, key: KeyFactory) -> None:
    env.clock.advance(days=180)  # July: GMT+3
    env.gateway.confirm_build("demo1")
    env.gateway.submit(market_buy(key()))
    request = env.demo1.requests_received[-1]
    assert request.server_offset_ms == 3 * 3_600_000
    assert server_ms(env.clock()) - int(env.clock().timestamp() * 1000) == 3 * 3_600_000
    assert timedelta(milliseconds=request.server_offset_ms) == timedelta(hours=3)


def test_reconcile_measures_time_offset(env: Env, key: KeyFactory) -> None:
    """Plan §2.6: every (re)connect re-measures the offset; a mismatch blocks opens."""
    assert env.gateway.health("demo1")["time_offset"] == "OK"  # fixture ran reconcile
    env.demo1.tick_age_ms = -3_600_000
    env.gateway.reconcile("demo1")
    assert env.gateway.health("demo1")["time_offset"] == "MISMATCH"
    assert_blocked(env, env.gateway.submit(market_buy(key())).reason, Reason.TIME_OFFSET_MISMATCH)
