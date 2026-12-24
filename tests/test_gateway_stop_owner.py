"""Stop (T08, T09), ownership and modify limit (T18), isolation (B11). Fixture results."""

from dataclasses import replace

from conftest import Env, KeyFactory, far_buy_limit, market_buy

from moonie.gateway import ModifyCommand
from moonie.reasons import Reason


def modify(key: str, ticket: int, sl: float, tp: float, price: float = 0.0) -> ModifyCommand:
    return ModifyCommand("demo1", key, ticket, sl=sl, tp=tp, price=price)


# --- T08 / T09 stop ---------------------------------------------------------------


def test_t08_stop_cancels_bot_pendings_keeps_positions_and_host(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    pending = env.gateway.submit(far_buy_limit(key()))
    position = env.gateway.submit(market_buy(key(), symbol="SILVER"))
    host_ticket = env.demo1.host_places_pending()
    assert pending.state == position.state == "ACCEPTED"

    results = env.gateway.set_stop("demo1", True)
    assert [r.state for r in results] == ["ACCEPTED"]
    assert [o.ticket for o in env.demo1.orders] == [host_ticket]  # Host order untouched
    assert len(env.demo1.positions) == 1 and env.demo1.positions[0].sl == 3990.0


def test_t08_stop_blocks_opening_and_risk_increase_allows_reduction(
    env: Env, key: KeyFactory
) -> None:
    pending = env.gateway.submit(far_buy_limit(key()))
    assert pending.broker_ticket
    env.store.set_stop("demo1", True, env.clock())  # stop without auto-cancel, to probe
    sent = len(env.demo1.requests_received)
    assert env.gateway.submit(market_buy(key(), symbol="GOLD")).reason == Reason.STOP_ACTIVE
    widen = env.gateway.modify(modify(key(), pending.broker_ticket, sl=3880.0, tp=3930.0))
    assert widen.reason == Reason.STOP_ACTIVE
    assert len(env.demo1.requests_received) == sent  # three blocks, zero requests
    env.demo1.tick_age_ms = 60_000  # quote stale: cancel must still go out
    assert env.gateway.cancel("demo1", key(), pending.broker_ticket).state == "ACCEPTED"


def test_t09_restart_keeps_stop_and_cancels_after_reconcile(env: Env, key: KeyFactory) -> None:
    pending = env.gateway.submit(far_buy_limit(key()))
    assert pending.state == "ACCEPTED"
    env.store.set_stop("demo1", True, env.clock())
    gateway = env.restart()
    assert gateway.health("demo1")["stop_on"] is True
    gateway.reconcile("demo1")  # stop still on → its cancels run now
    assert env.demo1.orders == []
    assert gateway.submit(market_buy(key())).reason == Reason.STOP_ACTIVE
    gateway.set_stop("demo1", False)
    assert gateway.submit(market_buy(key())).state == "ACCEPTED"


def test_t09_modify_counter_survives_restart(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    ticket = placed.broker_ticket or 0
    for sl in (3891.0, 3892.0, 3893.0):
        assert env.gateway.modify(modify(key(), ticket, sl=sl, tp=3930.0)).state == "ACCEPTED"
        env.clock.advance(seconds=61)
    gateway = env.restart()
    gateway.reconcile("demo1")
    assert gateway.modify(modify(key(), ticket, sl=3894.0, tp=3930.0)).reason == (
        Reason.MODIFY_LIMIT
    )


# --- T18 ownership and modify limit -------------------------------------------------


def test_t18_host_order_is_read_only(env: Env, key: KeyFactory) -> None:
    host = env.demo1.host_places_pending()
    before = list(env.demo1.orders)
    for result in (
        env.gateway.modify(modify(key(), host, sl=2995.0, tp=3100.0)),
        env.gateway.cancel("demo1", key(), host),
        env.gateway.close("demo1", key(), host),
    ):
        assert result.reason == Reason.NOT_OWNER
    assert env.demo1.orders == before
    assert env.demo1.requests_received == []


def test_t18_foreign_magic_with_bot_ticket_number_is_not_owner(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    env.demo1.orders = [replace(o, magic=0) for o in env.demo1.orders]
    result = env.gateway.cancel("demo1", key(), placed.broker_ticket or 0)
    assert result.reason == Reason.NOT_OWNER


def test_t18_modify_limit_count_and_interval(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    ticket = placed.broker_ticket or 0
    assert env.gateway.modify(modify(key(), ticket, sl=3891.0, tp=3930.0)).state == "ACCEPTED"
    too_soon = env.gateway.modify(modify(key(), ticket, sl=3892.0, tp=3930.0))
    assert too_soon.reason == Reason.MODIFY_LIMIT  # < 60 s
    env.clock.advance(seconds=60)
    assert env.gateway.modify(modify(key(), ticket, sl=3892.0, tp=3930.0)).state == "ACCEPTED"
    env.clock.advance(seconds=60)
    assert env.gateway.modify(modify(key(), ticket, sl=3893.0, tp=3930.0)).state == "ACCEPTED"
    env.clock.advance(seconds=600)
    sent = len(env.demo1.requests_received)
    fourth = env.gateway.modify(modify(key(), ticket, sl=3894.0, tp=3930.0))
    assert fourth.reason == Reason.MODIFY_LIMIT and len(env.demo1.requests_received) == sent
    assert env.gateway.cancel("demo1", key(), ticket).state == "ACCEPTED"  # cancel unlimited


def test_t18_close_after_modify_limit(env: Env, key: KeyFactory) -> None:
    opened = env.gateway.submit(market_buy(key()))
    ticket = opened.broker_ticket or 0
    for sl in (3991.0, 3992.0, 3993.0):
        assert env.gateway.modify(modify(key(), ticket, sl=sl, tp=4020.0)).state == "ACCEPTED"
        env.clock.advance(seconds=61)
    assert env.gateway.close("demo1", key(), ticket).state == "ACCEPTED"


def test_worker_second_layer_lot_cap(env: Env, key: KeyFactory) -> None:
    """If the Gateway check were bypassed, the worker still refuses (C2)."""
    from moonie.worker_api import Action, OrderKind, OrderRequest, Side

    request = OrderRequest(
        action=Action.OPEN,
        expected_login=env.demo1.login,
        expected_server=env.demo1.server,
        magic=26120001,
        symbol="GOLD",
        side=Side.BUY,
        kind=OrderKind.MARKET,
        volume=1.0,
        max_lot=0.01,
    )
    assert env.demo1.send(request).reason == "LOT_ABOVE_CAP"
    assert env.demo1.requests_to_mt5 == []


# --- B11 isolation -----------------------------------------------------------------


def test_b11_demo1_traffic_never_touches_demo2(env: Env, key: KeyFactory) -> None:
    env.demo2.host_places_pending()
    before = (list(env.demo2.orders), list(env.demo2.positions))
    pending = env.gateway.submit(far_buy_limit(key()))
    env.gateway.cancel("demo1", key(), pending.broker_ticket or 0)
    env.gateway.submit(market_buy(key()))
    env.gateway.set_stop("demo1", True)
    assert (env.demo2.orders, env.demo2.positions) == before
    assert env.demo2.requests_received == []


def test_b11_worker_pointed_at_wrong_terminal(env: Env, key: KeyFactory) -> None:
    """Demo 1 config, but the worker is logged into Demo 2's terminal."""
    env.demo1.login = env.demo2.login
    result = env.gateway.submit(far_buy_limit(key()))
    assert result.reason == Reason.ACCOUNT_MISMATCH
    assert env.gateway.health("demo1")["identity_ok"] is False


# --- session end (Host 2026-12-24: 19:00-23:00 VN, no overnight positions) -------


def test_session_end_cancels_and_closes_bot_keeps_host(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    pending = env.gateway.submit(far_buy_limit(key()))
    position = env.gateway.submit(market_buy(key(), symbol="SILVER"))
    host_order = env.demo1.host_places_pending()
    host_position = env.demo1.host_opens_position("GOLD")
    assert pending.state == position.state == "ACCEPTED"

    report = env.gateway.session_end("demo1")
    assert report.flat and report.reason is None
    assert [r.state for r in report.cancels] == ["ACCEPTED"]
    assert [r.state for r in report.closes] == ["ACCEPTED"]
    assert [o.ticket for o in env.demo1.orders] == [host_order]
    assert [p.ticket for p in env.demo1.positions] == [host_position]
    assert env.gateway.health("demo1")["stop_on"] is True
    assert env.gateway.submit(far_buy_limit(key())).reason == Reason.STOP_ACTIVE


def test_session_end_is_flat_with_nothing_open(env: Env) -> None:
    env.gateway.reconcile("demo1")
    report = env.gateway.session_end("demo1")
    assert report.flat and report.cancels == [] and report.closes == []


def test_session_end_after_restart_reconciles_first(env: Env, key: KeyFactory) -> None:
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"
    gateway = env.restart()  # startup locked
    report = gateway.session_end("demo1")
    assert report.flat and env.demo1.orders == []


def test_session_end_not_flat_when_close_rejected(env: Env, key: KeyFactory) -> None:
    opened = env.gateway.submit(market_buy(key()))
    assert opened.state == "ACCEPTED"
    env.demo1.fail_next_send = "refused"
    report = env.gateway.session_end("demo1")
    assert not report.flat and report.reason == Reason.SESSION_NOT_FLAT
    assert report.remaining_positions == [env.demo1.positions[0].ticket]


def test_session_end_worker_down(env: Env, key: KeyFactory) -> None:
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"
    env.demo1.connected = False
    report = env.gateway.session_end("demo1")
    assert not report.flat and report.reason == Reason.DISCONNECTED
    assert env.store.stop_on("demo1")
