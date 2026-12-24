"""Duplicate submit, timeout, crash, restart (T05, T06, T07, T09). Fixture results.

Brief 4.4: each open intent creates at most one broker order; an unknown
outcome blocks new opens until reconcile settles it.
"""

import contextlib
import threading

from conftest import Env, KeyFactory, far_buy_limit, market_buy

from moonie.reasons import Reason


def test_t05_concurrent_same_key_one_broker_order(env: Env) -> None:
    command = far_buy_limit("same-key")
    results = []
    barrier = threading.Barrier(8)

    def submit() -> None:
        barrier.wait()
        results.append(env.gateway.submit(command))

    threads = [threading.Thread(target=submit) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(env.demo1.requests_to_mt5) == 1
    assert len(env.demo1.orders) == 1
    assert len({r.intent_id for r in results}) == 1
    assert sum(not r.duplicate for r in results) == 1


def test_t05_same_key_different_payload_is_a_conflict(env: Env) -> None:
    assert env.gateway.submit(far_buy_limit("k")).state == "ACCEPTED"
    result = env.gateway.submit(far_buy_limit("k", price=3800.0, sl=3790.0, tp=3830.0))
    assert result.reason == Reason.IDEMPOTENCY_CONFLICT
    assert len(env.demo1.requests_to_mt5) == 1


def test_t06_crash_after_send_then_retry_same_key(env: Env) -> None:
    # MT5 accepts, but the Gateway never stores the answer (timeout / crash).
    env.demo1.fail_next_send = "timeout_after"
    first = env.gateway.submit(far_buy_limit("k1"))
    assert first.state == "UNKNOWN" and first.reason == Reason.WORKER_TIMEOUT
    assert len(env.demo1.orders) == 1

    gateway = env.restart()
    retry = gateway.submit(far_buy_limit("k1"))
    assert retry.duplicate and retry.state == "UNKNOWN"  # replayed, not resent
    report = gateway.reconcile("demo1")
    assert first.intent_id in report.resolved
    after = gateway.submit(far_buy_limit("k1"))
    assert after.state == "RECONCILED" and after.broker_ticket == env.demo1.orders[0].ticket
    assert len(env.demo1.requests_to_mt5) == 1  # exactly one broker order


def test_t06_reconcile_without_comment_uses_one_per_symbol(env: Env) -> None:
    """If XM drops the comment (TBD/POC T11b), the magic + symbol rule still matches."""
    from dataclasses import replace

    env.demo1.fail_next_send = "timeout_after"
    first = env.gateway.submit(far_buy_limit("k1"))
    env.demo1.orders = [replace(o, comment="") for o in env.demo1.orders]
    report = env.restart().reconcile("demo1")
    assert first.intent_id in report.resolved


def test_t07_timeout_blocks_new_opens_until_reconcile(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    env.demo1.fail_next_send = "timeout_before"  # nothing reached MT5
    first = env.gateway.submit(far_buy_limit(key()))
    assert first.state == "UNKNOWN"
    blocked = env.gateway.submit(market_buy(key(), symbol="SILVER"))
    assert blocked.reason == Reason.UNRESOLVED_UNKNOWN

    report = env.gateway.reconcile("demo1")
    assert first.intent_id in report.unresolved  # not found: stays UNKNOWN
    assert env.gateway.submit(market_buy(key(), symbol="SILVER")).reason == (
        Reason.UNRESOLVED_UNKNOWN
    )
    # Host confirms after checking the terminal; reconcile runs once more first.
    assert first.intent_id is not None
    resolved = env.gateway.resolve_not_found("demo1", first.intent_id)
    assert resolved.state == "RECONCILED" and resolved.reason == Reason.HOST_CONFIRMED_NOT_FOUND
    assert env.gateway.submit(market_buy(key(), symbol="SILVER")).state == "ACCEPTED"


def test_t07_cancel_allowed_while_unknown(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    env.demo1.fail_next_send = "timeout_before"
    env.gateway.submit(market_buy(key(), symbol="SILVER"))
    assert placed.broker_ticket
    assert env.gateway.cancel("demo1", key(), placed.broker_ticket).state == "ACCEPTED"


def test_refused_connection_is_rejected_not_unknown(env: Env, key: KeyFactory) -> None:
    env.demo1.fail_next_send = "refused"
    result = env.gateway.submit(far_buy_limit(key()))
    assert result.state == "REJECTED" and result.reason == Reason.DISCONNECTED


def test_broker_reject_keeps_retcode(env: Env, key: KeyFactory) -> None:
    env.demo1.reject_retcode = 10019  # no money
    result = env.gateway.submit(far_buy_limit(key()))
    assert result.state == "REJECTED" and result.retcode == 10019
    assert result.reason == Reason.BROKER_REJECTED


def test_reconcile_drops_tickets_closed_outside_moonie(env: Env, key: KeyFactory) -> None:
    opened = env.gateway.submit(market_buy(key()))
    env.demo1.positions.clear()  # SL hit at the broker
    report = env.gateway.reconcile("demo1")
    assert opened.broker_ticket in report.deactivated_tickets
    assert env.gateway.submit(market_buy(key())).state == "ACCEPTED"


def test_reconcile_reports_orphans_and_blocks_duplicates(env: Env, key: KeyFactory) -> None:
    """A bot-magic order with no intent (DB lost) is not owned, but still counts."""
    placed = env.gateway.submit(far_buy_limit(key()))
    env.store.deactivate_ticket("demo1", placed.broker_ticket or 0)
    report = env.gateway.reconcile("demo1")
    assert placed.broker_ticket in report.orphan_tickets
    assert env.gateway.submit(market_buy(key())).reason == Reason.DUPLICATE_EXPOSURE
    cancel = env.gateway.cancel("demo1", key(), placed.broker_ticket or 0)
    assert cancel.reason == Reason.NOT_OWNER


class _Crash(BaseException):
    """Stands for the process dying (kill -9) at a chosen point."""


def test_t06_crash_before_send_leaves_no_stuck_intent(env: Env) -> None:
    """Seen on XM Demo 2026-12-24: kill -9 during the checks left the intent NEW."""
    command = far_buy_limit("crash-before-send")

    def die(*_: object) -> None:
        raise _Crash

    env.gateway._prepare = die  # type: ignore[method-assign]
    with contextlib.suppress(_Crash):
        env.gateway.submit(command)
    gateway = env.restart()
    report = gateway.reconcile("demo1")
    again = gateway.submit(command)
    assert len(report.resolved) == 1
    assert (again.state, again.reason, again.duplicate) == (
        "BLOCKED",
        Reason.GATEWAY_RESTARTED,
        True,
    )
    assert env.demo1.requests_to_mt5 == []
    # A new key works normally.
    assert gateway.submit(far_buy_limit("crash-before-send-2")).state == "ACCEPTED"


def test_t06_crash_after_send_resend_is_not_duplicated(env: Env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Crash after the broker accepted but before the result was stored."""
    from moonie import gateway as gateway_module

    def die(code: int) -> None:
        raise _Crash

    monkeypatch.setenv(gateway_module.CRASH_AFTER_SEND_ENV, "1")
    monkeypatch.setattr(gateway_module.os, "_exit", die)
    command = far_buy_limit("crash-after-send")
    with contextlib.suppress(_Crash):
        env.gateway.submit(command)
    monkeypatch.delenv(gateway_module.CRASH_AFTER_SEND_ENV)
    gateway = env.restart()
    gateway.reconcile("demo1")
    again = gateway.submit(command)
    assert again.state in ("RECONCILED", "ACCEPTED") and again.duplicate
    assert len(env.demo1.requests_to_mt5) == 1 and len(env.demo1.orders) == 1
