"""Pure risk rules (T04, C1, C2) without I/O."""

from datetime import UTC, datetime

from fakes import GOLD

from moonie import risk
from moonie.config import RiskProfile
from moonie.reasons import Reason
from moonie.worker_api import OrderKind, Side, Tick

PROFILE = RiskProfile(
    risk_per_trade_pct=1.0,
    daily_loss_pct=3.0,
    weekly_loss_pct=6.0,
    open_risk_pct=3.0,
    max_positions=3,
)
TICK = Tick(time_msc=0, bid=4000.0, ask=4000.2)


def test_volume_rules() -> None:
    assert risk.check_volume(0.01, GOLD, 0.01) is None
    assert risk.check_volume(0.02, GOLD, 0.01) is Reason.LOT_ABOVE_CAP
    assert risk.check_volume(0.005, GOLD, 0.01) is Reason.VOLUME_BELOW_MIN
    assert risk.check_volume(0.015, GOLD, 1.0) is Reason.VOLUME_STEP_INVALID


def test_stop_rules() -> None:
    assert risk.check_stops(Side.BUY, 4000, 0, 4020, GOLD) is Reason.SL_REQUIRED
    assert risk.check_stops(Side.BUY, 4000, 3990, 0, GOLD) is Reason.TP_REQUIRED
    assert risk.check_stops(Side.BUY, 4000, 4010, 4020, GOLD) is Reason.INVALID_STOPS
    assert risk.check_stops(Side.SELL, 4000, 4010, 3980, GOLD) is None
    wide = GOLD.__class__(**{**GOLD.__dict__, "stops_level": 2000})  # 20 USD
    assert risk.check_stops(Side.BUY, 4000, 3990, 4050, wide) is Reason.STOP_DISTANCE_TOO_SMALL


def test_pending_price_side() -> None:
    assert risk.check_pending_price(Side.BUY, OrderKind.LIMIT, 3900, TICK, GOLD) is None
    assert (
        risk.check_pending_price(Side.BUY, OrderKind.LIMIT, 4100, TICK, GOLD)
        is Reason.INVALID_PENDING_PRICE
    )
    assert risk.check_pending_price(Side.SELL, OrderKind.STOP, 3900, TICK, GOLD) is None


def test_net_rr_counts_costs_once() -> None:
    profile = RiskProfile(**{**PROFILE.model_dump(), "commission_per_lot": 100.0})
    econ = risk.economics(profit_at_sl=-10.0, profit_at_tp=16.0, volume=0.01, profile=profile)
    assert econ.loss == 11.0 and econ.gain == 15.0  # 1 USD commission each side
    assert risk.check_trade_risk(econ, 0.01, GOLD, 10_000, profile) is Reason.RR_BELOW_MIN


def test_small_account_blocks_instead_of_shrinking() -> None:
    econ = risk.TradeEconomics(loss=10.0, gain=20.0)
    # 100 USD account, 1% budget = 1 USD; even 0.01 lot loses 10 USD.
    assert risk.check_trade_risk(econ, 0.01, GOLD, 100, PROFILE) is Reason.VOLUME_BELOW_MIN
    big = risk.TradeEconomics(loss=200.0, gain=400.0)
    assert risk.check_trade_risk(big, 0.02, GOLD, 10_000, PROFILE) is (
        Reason.RISK_PER_TRADE_EXCEEDED
    )


def counters(**overrides: float) -> risk.CounterState:
    values = {
        "equity": 10_000.0,
        "day_start_equity": 10_000.0,
        "week_start_equity": 10_000.0,
        "open_risk": 0.0,
        "exposure_count": 0,
    }
    values.update(overrides)
    return risk.CounterState(**values)  # type: ignore[arg-type]


def test_profile_counters() -> None:  # C1
    assert risk.check_counters(counters(), 10, PROFILE) is None
    assert risk.check_counters(counters(equity=9_700), 10, PROFILE) is Reason.DAILY_LOSS_LIMIT
    weekly = counters(equity=9_400, day_start_equity=9_500)
    assert risk.check_counters(weekly, 10, PROFILE) is Reason.WEEKLY_LOSS_LIMIT
    assert risk.check_counters(counters(open_risk=295), 10, PROFILE) is Reason.OPEN_RISK_LIMIT
    assert risk.check_counters(counters(exposure_count=3), 10, PROFILE) is Reason.MAX_POSITIONS


def test_period_keys_are_utc_day_and_iso_week() -> None:
    sunday = datetime(2026, 1, 18, 23, 0, tzinfo=UTC)
    monday = datetime(2026, 1, 19, 0, 30, tzinfo=UTC)
    assert risk.day_key(sunday) != risk.day_key(monday)
    assert risk.week_key(sunday) == "2026-W03"
    assert risk.week_key(monday) == "2026-W04"


def test_modify_risk_direction() -> None:
    widen = risk.modify_increases_risk(
        Side.BUY, is_pending=False, old_entry=4000, old_sl=3990, new_entry=4000, new_sl=3980
    )
    tighten = risk.modify_increases_risk(
        Side.BUY, is_pending=False, old_entry=4000, old_sl=3990, new_entry=4000, new_sl=4005
    )
    remove = risk.modify_increases_risk(
        Side.SELL, is_pending=False, old_entry=4000, old_sl=4010, new_entry=4000, new_sl=0
    )
    move_pending = risk.modify_increases_risk(
        Side.BUY, is_pending=True, old_entry=3900, old_sl=3890, new_entry=3950, new_sl=3940
    )
    assert widen and not tighten and remove and move_pending
