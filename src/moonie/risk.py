"""Pure order checks used by the Gateway (brief 4.4–4.5, plan §2.3).

No I/O here: the Gateway gathers broker data, these functions decide.
"""

from dataclasses import dataclass
from datetime import datetime

from moonie.config import RiskProfile
from moonie.reasons import Reason
from moonie.worker_api import OrderKind, Side, SymbolSpec, Tick

_EPS = 1e-9


def check_volume(volume: float, spec: SymbolSpec, max_lot: float) -> Reason | None:
    if volume > max_lot + _EPS:
        return Reason.LOT_ABOVE_CAP
    if volume < spec.volume_min - _EPS:
        return Reason.VOLUME_BELOW_MIN
    if volume > spec.volume_max + _EPS:
        return Reason.VOLUME_ABOVE_MAX
    steps = (volume - spec.volume_min) / spec.volume_step
    if abs(steps - round(steps)) > 1e-6:
        return Reason.VOLUME_STEP_INVALID
    return None


def check_stops(side: Side, entry: float, sl: float, tp: float, spec: SymbolSpec) -> Reason | None:
    """SL/TP present, on the correct side, and at least stops_level away."""
    if sl <= 0:
        return Reason.SL_REQUIRED
    if tp <= 0:
        return Reason.TP_REQUIRED
    ordered = sl < entry < tp if side is Side.BUY else tp < entry < sl
    if not ordered:
        return Reason.INVALID_STOPS
    min_distance = spec.stops_level * spec.point
    if abs(entry - sl) + _EPS < min_distance or abs(tp - entry) + _EPS < min_distance:
        return Reason.STOP_DISTANCE_TOO_SMALL
    return None


def entry_price(side: Side, kind: OrderKind, pending_price: float, tick: Tick) -> float:
    if kind is OrderKind.MARKET:
        return tick.ask if side is Side.BUY else tick.bid
    return pending_price


def check_pending_price(
    side: Side, kind: OrderKind, price: float, tick: Tick, spec: SymbolSpec
) -> Reason | None:
    """A LIMIT must be on the favourable side of the market, a STOP on the other."""
    if kind is OrderKind.MARKET:
        return None
    reference = tick.ask if side is Side.BUY else tick.bid
    below = price < reference
    wants_below = (side is Side.BUY) == (kind is OrderKind.LIMIT)
    if price <= 0 or below != wants_below:
        return Reason.INVALID_PENDING_PRICE
    if abs(price - reference) + _EPS < spec.stops_level * spec.point:
        return Reason.INVALID_PENDING_PRICE
    return None


@dataclass(frozen=True)
class TradeEconomics:
    """Expected net loss at SL and net gain at TP, in account currency."""

    loss: float
    gain: float

    @property
    def net_rr(self) -> float:
        return self.gain / self.loss if self.loss > 0 else 0.0


def economics(
    profit_at_sl: float, profit_at_tp: float, volume: float, profile: RiskProfile
) -> TradeEconomics:
    """Costs are counted once: round-trip commission is taken from both sides."""
    commission = profile.commission_per_lot * volume
    return TradeEconomics(loss=-profit_at_sl + commission, gain=profit_at_tp - commission)


def check_trade_risk(
    econ: TradeEconomics, volume: float, spec: SymbolSpec, equity: float, profile: RiskProfile
) -> Reason | None:
    """Net R:R and the risk-per-trade budget. Never shrinks volume or SL."""
    if econ.loss <= 0:
        return Reason.INVALID_STOPS
    if econ.net_rr + _EPS < profile.min_net_rr:
        return Reason.RR_BELOW_MIN
    budget = equity * profile.risk_per_trade_pct / 100
    if econ.loss <= budget + _EPS:
        return None
    loss_at_min_lot = econ.loss * spec.volume_min / volume
    if loss_at_min_lot > budget + _EPS:
        return Reason.VOLUME_BELOW_MIN
    return Reason.RISK_PER_TRADE_EXCEEDED


def day_key(at_utc: datetime) -> str:
    return at_utc.date().isoformat()


def week_key(at_utc: datetime) -> str:
    year, week, _ = at_utc.isocalendar()  # ISO weeks start on Monday
    return f"{year}-W{week:02d}"


@dataclass(frozen=True)
class CounterState:
    equity: float
    day_start_equity: float
    week_start_equity: float
    open_risk: float  # expected loss at SL of active bot orders/positions
    exposure_count: int  # all positions (bot + Host) + bot pending orders


def check_counters(state: CounterState, new_risk: float, profile: RiskProfile) -> Reason | None:
    """Profile limits (C1). Reaching a limit blocks new orders only."""

    def loss_pct(start: float) -> float:
        return (start - state.equity) / start * 100 if start > 0 else 0.0

    if loss_pct(state.day_start_equity) + _EPS >= profile.daily_loss_pct:
        return Reason.DAILY_LOSS_LIMIT
    if loss_pct(state.week_start_equity) + _EPS >= profile.weekly_loss_pct:
        return Reason.WEEKLY_LOSS_LIMIT
    if state.equity <= 0:
        return Reason.OPEN_RISK_LIMIT
    if (state.open_risk + new_risk) / state.equity * 100 > profile.open_risk_pct + _EPS:
        return Reason.OPEN_RISK_LIMIT
    if state.exposure_count + 1 > profile.max_positions:
        return Reason.MAX_POSITIONS
    return None


def sl_risk_distance(side: Side, entry: float, sl: float) -> float:
    """Signed distance to SL in the losing direction (≤ 0 means SL locks profit)."""
    if sl <= 0:
        return float("inf")
    return entry - sl if side is Side.BUY else sl - entry


def modify_increases_risk(
    side: Side,
    *,
    is_pending: bool,
    old_entry: float,
    old_sl: float,
    new_entry: float,
    new_sl: float,
) -> bool:
    """Removing SL, widening it, or moving a pending's price counts as more risk."""
    if new_sl <= 0:
        return True
    if is_pending and abs(new_entry - old_entry) > _EPS:
        return True
    return (
        sl_risk_distance(side, new_entry, new_sl) > sl_risk_distance(side, old_entry, old_sl) + _EPS
    )
