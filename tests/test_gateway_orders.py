"""Order checks: T04 (incl. C1, C2), T19 one-per-symbol, lifecycle. Fixture results."""

from conftest import Env, KeyFactory, config_data, far_buy_limit, market_buy

from moonie.config import MoonieConfig
from moonie.gateway import Gateway, ModifyCommand
from moonie.reasons import Reason
from moonie.worker_api import Side


def test_lifecycle_pending_modify_cancel(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    assert placed.state == "ACCEPTED" and placed.broker_ticket
    ticket = placed.broker_ticket
    tightened = env.gateway.modify(_modify(key(), ticket, sl=3895.0, tp=3930.0))
    assert tightened.state == "ACCEPTED"
    assert env.demo1.orders[0].sl == 3895.0
    cancelled = env.gateway.cancel("demo1", key(), ticket)
    assert cancelled.state == "ACCEPTED" and env.demo1.orders == []


def test_lifecycle_market_close(env: Env, key: KeyFactory) -> None:
    opened = env.gateway.submit(market_buy(key()))
    assert opened.broker_ticket
    closed = env.gateway.close("demo1", key(), opened.broker_ticket)
    assert closed.state == "ACCEPTED" and env.demo1.positions == []
    # The symbol is free again.
    assert env.gateway.submit(market_buy(key())).state == "ACCEPTED"


def test_filled_pending_is_still_owned(env: Env, key: KeyFactory) -> None:
    placed = env.gateway.submit(far_buy_limit(key()))
    assert placed.broker_ticket
    env.demo1.fill_pending(placed.broker_ticket)
    closed = env.gateway.close("demo1", key(), placed.broker_ticket)
    assert closed.state == "ACCEPTED"


def test_t19_second_order_same_symbol_blocked(env: Env, key: KeyFactory) -> None:
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"
    sent_before = len(env.demo1.requests_received)
    result = env.gateway.submit(market_buy(key()))
    assert result.reason == Reason.DUPLICATE_EXPOSURE
    assert len(env.demo1.requests_received) == sent_before


def test_t04_lot_above_cap(env: Env, key: KeyFactory) -> None:  # C2
    result = env.gateway.submit(market_buy(key(), volume=0.02))
    assert result.reason == Reason.LOT_ABOVE_CAP and env.demo1.requests_received == []


def test_t04_missing_or_wrong_stops(env: Env, key: KeyFactory) -> None:
    assert env.gateway.submit(market_buy(key(), sl=0.0)).reason == Reason.SL_REQUIRED
    assert env.gateway.submit(market_buy(key(), sl=4010.0)).reason == Reason.INVALID_STOPS


def test_t04_net_rr_below_1_5(env: Env, key: KeyFactory) -> None:
    result = env.gateway.submit(market_buy(key(), tp=4010.0))  # gain 9.8 / loss 10.2
    assert result.reason == Reason.RR_BELOW_MIN


def test_t04_small_account_blocked_not_resized(env: Env, key: KeyFactory) -> None:
    env.demo1.equity = 100.0  # target profile: Demo 100 USD
    result = env.gateway.submit(market_buy(key()))
    assert result.reason == Reason.VOLUME_BELOW_MIN
    assert env.demo1.requests_received == []


def test_t04_margin_insufficient(env: Env, key: KeyFactory) -> None:
    env.demo1.leverage = 1  # 0.01 lot GOLD needs ≈ 4000 USD margin
    env.demo1.equity = 3_000.0
    result = env.gateway.submit(market_buy(key()))
    assert result.reason == Reason.MARGIN_INSUFFICIENT


def test_c1_daily_loss_limit(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"  # day anchor 10 000
    env.demo1.equity = 9_690.0  # -3.1 % today
    result = env.gateway.submit(market_buy(key(), symbol="SILVER"))
    assert result.reason == Reason.DAILY_LOSS_LIMIT


def test_c1_daily_anchor_survives_restart(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"
    env.demo1.equity = 9_650.0
    gateway = env.restart()
    gateway.reconcile("demo1")
    assert gateway.submit(market_buy(key(), symbol="SILVER")).reason == Reason.DAILY_LOSS_LIMIT


def test_c1_new_day_resets_daily_anchor(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"
    env.demo1.equity = 9_650.0  # -3.5 %: daily limit today, under the 6 % weekly limit
    env.clock.advance(days=1)  # Thursday, same ISO week
    result = env.gateway.submit(market_buy(key(), symbol="SILVER"))
    assert result.state == "ACCEPTED", result


def test_c1_weekly_loss_limit(env: Env, key: KeyFactory) -> None:
    env.demo1.specs["SILVER"] = env.demo1.specs["GOLD"]
    assert env.gateway.submit(far_buy_limit(key())).state == "ACCEPTED"  # week anchor 10 000
    env.clock.advance(days=1)
    env.demo1.equity = 9_380.0  # -6.2 % this week; first check of the day sets day anchor
    result = env.gateway.submit(market_buy(key(), symbol="SILVER"))
    assert result.reason == Reason.WEEKLY_LOSS_LIMIT


def test_c1_max_positions_counts_host_positions(env: Env, key: KeyFactory) -> None:
    for symbol in ("A", "B"):
        env.demo1.specs[symbol] = env.demo1.specs["GOLD"]
    env.demo1.host_opens_position("H1")
    env.demo1.host_opens_position("H2")
    assert env.gateway.submit(market_buy(key(), symbol="A")).state == "ACCEPTED"  # 3rd
    result = env.gateway.submit(market_buy(key(), symbol="B"))
    assert result.reason == Reason.MAX_POSITIONS


def test_c1_open_risk_limit(env: Env, key: KeyFactory) -> None:
    # With 1 % per trade, 3 % open risk and 3 positions the limit cannot be
    # reached by opens alone, so use a 2 % open-risk profile here.
    data = config_data()
    data["risk_profiles"]["demo_1pct"]["open_risk_pct"] = 2.0
    gateway = Gateway(
        MoonieConfig.model_validate(data),
        env.store,
        {"demo1": env.demo1},
        now=env.clock,
        clock_synced=lambda: True,
    )
    gateway.reconcile("demo1")
    for symbol in ("A", "B"):
        env.demo1.specs[symbol] = env.demo1.specs["GOLD"]
    env.demo1.equity = 1_500.0  # 1 % = 15 per trade, 2 % = 30 open
    ok = gateway.submit(market_buy(key(), symbol="A", sl=3986.0, tp=4030.0))  # risk 14.2
    assert ok.state == "ACCEPTED", ok
    ok = gateway.submit(market_buy(key(), symbol="B", sl=3986.0, tp=4030.0))  # 28.4
    assert ok.state == "ACCEPTED", ok
    result = gateway.submit(market_buy(key(), sl=3986.0, tp=4030.0))  # 42.6 > 30
    assert result.reason == Reason.OPEN_RISK_LIMIT


def test_sell_side_market(env: Env, key: KeyFactory) -> None:
    result = env.gateway.submit(market_buy(key(), side=Side.SELL, sl=4010.0, tp=3980.0))
    assert result.state == "ACCEPTED", result


def _modify(k: str, ticket: int, *, sl: float, tp: float, price: float = 0.0) -> ModifyCommand:
    return ModifyCommand("demo1", k, ticket, sl=sl, tp=tp, price=price)


def test_poc_lifecycle_cap_counts_market_opens(env: Env, key: KeyFactory) -> None:
    """Plan §5 option A: at most N market opens; pendings, close and cancel stay allowed."""
    data = config_data()
    data["risk_profiles"]["demo_1pct"]["max_market_opens"] = 2
    env.config = MoonieConfig.model_validate(data)
    env.gateway = env._make_gateway()
    env.gateway.reconcile("demo1")
    for _ in range(2):
        opened = env.gateway.submit(market_buy(key()))
        assert opened.state == "ACCEPTED" and opened.broker_ticket
        assert env.gateway.close("demo1", key(), opened.broker_ticket).state == "ACCEPTED"
    sent = len(env.demo1.requests_received)
    third = env.gateway.submit(market_buy(key()))
    assert (third.state, third.reason) == ("BLOCKED", Reason.MARKET_OPEN_LIMIT)
    assert len(env.demo1.requests_received) == sent  # nothing reached the worker
    placed = env.gateway.submit(far_buy_limit(key()))
    assert placed.state == "ACCEPTED" and placed.broker_ticket
    assert env.gateway.cancel("demo1", key(), placed.broker_ticket).state == "ACCEPTED"
    # The count survives a restart (it lives in the intent store).
    env.restart().reconcile("demo1")
    assert env.gateway.submit(market_buy(key())).reason == Reason.MARKET_OPEN_LIMIT
