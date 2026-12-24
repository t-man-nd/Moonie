"""Gateway: the only component allowed to send orders (plan §2, docs/structure/02).

Every write command goes through the same chain, top to bottom; the first
failing check returns its reason code and nothing is sent to MT5:

1. account / mode may write          5. exposure (open) or ownership (others)
2. idempotency key (claim or replay)  6. order checks + profile counters (open)
3. startup lock, worker health,          or modify limit (modify)
   account identity                   7. intent SUBMITTING written, then send
4. stop / UNKNOWN / clock / offset
   (only for risk-increasing commands)

Commands for one account are serialised by a lock: the worker has a single
MT5 thread anyway, and this keeps exposure checks race-free.
"""

import hashlib
import json
import os
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from moonie import risk
from moonie.config import Account, Mode, MoonieConfig
from moonie.ids import comment_for, new_ulid
from moonie.reasons import Reason
from moonie.store import BotTicket, IntentRow, IntentState, Store
from moonie.timeconv import expected_server_offset, measure_server_offset
from moonie.worker_api import (
    Action,
    BrokerOrder,
    BrokerPosition,
    BrokerSnapshot,
    OrderKind,
    OrderRequest,
    SendResult,
    Side,
    Worker,
    WorkerError,
)

OFFSET_MAX_TICK_AGE = timedelta(minutes=10)
RECONCILE_HISTORY_MARGIN = timedelta(days=1)


def utc_now() -> datetime:
    return datetime.now(UTC)


def ntp_synchronized() -> bool:
    """`timedatectl` reports NTP sync (idea_v2 §20 time sync monitor)."""
    try:
        out = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.stdout.strip() == "yes"


# T06: crash right after the worker answered, before the result is stored.
CRASH_AFTER_SEND_ENV = "MOONIE_FAULT_CRASH_AFTER_SEND"


class OffsetStatus(StrEnum):
    UNMEASURED = "UNMEASURED"
    OK = "OK"
    MISMATCH = "MISMATCH"


# --- commands and results ---------------------------------------------------


@dataclass(frozen=True)
class OpenCommand:
    account_ref: str
    idempotency_key: str
    symbol: str
    side: Side
    kind: OrderKind
    volume: float
    sl: float
    tp: float
    price: float = 0.0  # pending orders only


@dataclass(frozen=True)
class ModifyCommand:
    account_ref: str
    idempotency_key: str
    ticket: int
    sl: float
    tp: float
    price: float = 0.0  # new pending price; 0 keeps the current one


@dataclass(frozen=True)
class TicketCommand:
    """CANCEL a pending order or CLOSE a position."""

    account_ref: str
    idempotency_key: str
    ticket: int
    action: Action


Command = OpenCommand | ModifyCommand | TicketCommand


@dataclass(frozen=True)
class CommandResult:
    state: str
    intent_id: str | None = None
    reason: str | None = None
    retcode: int | None = None
    broker_ticket: int | None = None
    duplicate: bool = False
    sent_to_worker: bool = False

    @classmethod
    def from_intent(cls, row: IntentRow, *, duplicate: bool = False) -> "CommandResult":
        return cls(
            state=row.state.value,
            intent_id=row.intent_id,
            reason=row.reason,
            retcode=row.retcode,
            broker_ticket=row.broker_ticket,
            duplicate=duplicate,
        )


@dataclass
class ReconcileReport:
    account_ref: str
    resolved: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    deactivated_tickets: list[int] = field(default_factory=list)
    orphan_tickets: list[int] = field(default_factory=list)
    unlocked: bool = False


@dataclass
class SessionEndReport:
    """End of a trading session: the bot must be flat (Host 2026-12-24:
    trade 19:00-23:00 Vietnam time, no position held overnight)."""

    account_ref: str
    flat: bool = False
    reason: str | None = None
    cancels: list[CommandResult] = field(default_factory=list)
    closes: list[CommandResult] = field(default_factory=list)
    remaining_orders: list[int] = field(default_factory=list)
    remaining_positions: list[int] = field(default_factory=list)
    unknown_intents: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Prepared:
    request: OrderRequest
    risk_amount: float
    bot_ticket: int | None = None  # ownership key (order ticket of the opening order)
    counts_as_modify: bool = False


class _Blocked(Exception):
    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.value)
        self.reason = reason


def _action_of(command: Command) -> Action:
    if isinstance(command, OpenCommand):
        return Action.OPEN
    if isinstance(command, ModifyCommand):
        return Action.MODIFY
    return command.action


def _request_hash(command: Command) -> str:
    payload = {k: v for k, v in asdict(command).items() if k != "idempotency_key"}
    payload["action"] = _action_of(command).value
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _find_order(snapshot: BrokerSnapshot, ticket: int) -> BrokerOrder | None:
    return next((o for o in snapshot.orders if o.ticket == ticket), None)


def _find_position(snapshot: BrokerSnapshot, ticket: int) -> BrokerPosition | None:
    return next((p for p in snapshot.positions if ticket in (p.ticket, p.identifier)), None)


# --- gateway -----------------------------------------------------------------


class Gateway:
    def __init__(
        self,
        config: MoonieConfig,
        store: Store,
        workers: Mapping[str, Worker],
        *,
        now: Callable[[], datetime] = utc_now,
        clock_synced: Callable[[], bool] = ntp_synchronized,
    ) -> None:
        self._config = config
        self._store = store
        self._workers = dict(workers)
        self._now = now
        self._clock_synced = clock_synced
        self._locks = {ref: threading.RLock() for ref in self._workers}
        # Locked at process start until reconcile succeeds (plan §2.3).
        self._startup_locked = set(self._workers)
        self._offset: dict[str, OffsetStatus] = dict.fromkeys(
            self._workers, OffsetStatus.UNMEASURED
        )

    # --- public commands -------------------------------------------------

    def submit(self, command: OpenCommand) -> CommandResult:
        return self._run(command)

    def modify(self, command: ModifyCommand) -> CommandResult:
        return self._run(command)

    def cancel(self, account_ref: str, idempotency_key: str, ticket: int) -> CommandResult:
        return self._run(TicketCommand(account_ref, idempotency_key, ticket, Action.CANCEL))

    def close(self, account_ref: str, idempotency_key: str, ticket: int) -> CommandResult:
        return self._run(TicketCommand(account_ref, idempotency_key, ticket, Action.CLOSE))

    def set_stop(self, account_ref: str, on: bool) -> list[CommandResult]:
        """Turn stop on/off. Turning it on cancels every bot pending order.

        Positions and their SL stay as they are; Host orders are not touched.
        """
        account = self._config.account(account_ref)
        if account is None:
            raise KeyError(account_ref)
        self._store.set_stop(account_ref, on, self._now())
        if not on or account_ref not in self._workers:
            return []
        with self._locks[account_ref]:
            return self._cancel_bot_pendings(account_ref)

    def session_end(self, account_ref: str) -> SessionEndReport:
        """Stop on, cancel bot pendings, close bot positions, then check flat.

        Stop stays on, so the next session starts blocked until the Host or
        the runner turns it off after a clean reconcile. Host orders (magic
        not ours or no bot intent) are never touched.
        """
        account = self._account(account_ref)
        report = SessionEndReport(account_ref)
        reason = self._account_write_reason(account)
        if reason is not None:
            report.reason = reason
            self._log_session_end(report)
            return report
        self._store.set_stop(account_ref, True, self._now())
        worker = self._worker(account_ref)
        with self._locks[account_ref]:
            try:
                if account_ref in self._startup_locked:
                    self._reconcile_locked(account, worker)
                report.cancels = self._cancel_bot_pendings(account_ref)
                snapshot = worker.snapshot()
                for bot in self._store.active_bot_tickets(account_ref):
                    if _find_position(snapshot, bot.ticket) is not None:
                        key = f"session-close:{new_ulid(self._now())}:{bot.ticket}"
                        cmd = TicketCommand(account_ref, key, bot.ticket, Action.CLOSE)
                        report.closes.append(self._run_locked(cmd))
                self._reconcile_locked(account, worker)
                snapshot = worker.snapshot()
            except WorkerError:
                report.reason = Reason.DISCONNECTED
                self._log_session_end(report)
                return report
        report.remaining_orders = [o.ticket for o in snapshot.orders if o.magic == account.magic]
        report.remaining_positions = [
            p.ticket for p in snapshot.positions if p.magic == account.magic
        ]
        report.unknown_intents = [
            i.intent_id
            for i in self._store.intents_in_states(
                account_ref, [IntentState.UNKNOWN, IntentState.SUBMITTING]
            )
        ]
        report.flat = not (
            report.remaining_orders or report.remaining_positions or report.unknown_intents
        )
        if not report.flat:
            report.reason = Reason.SESSION_NOT_FLAT
        self._log_session_end(report)
        return report

    def _log_session_end(self, report: SessionEndReport) -> None:
        event = "SESSION_END_FLAT" if report.flat else "SESSION_END_NOT_FLAT"
        self._store.log_event(report.account_ref, event, self._now(), asdict(report))

    def _cancel_bot_pendings(self, account_ref: str) -> list[CommandResult]:
        """Cancel every active bot pending order (AGENTS.md: on stop or limit)."""
        try:
            snapshot = self._workers[account_ref].snapshot()
        except WorkerError:
            self._store.log_event(account_ref, "STOP_CANCEL_SKIPPED", self._now())
            return [CommandResult(state=IntentState.BLOCKED.value, reason=Reason.DISCONNECTED)]
        results = []
        for bot in self._store.active_bot_tickets(account_ref):
            if _find_order(snapshot, bot.ticket) is not None:
                key = f"stop-cancel:{new_ulid(self._now())}:{bot.ticket}"
                cmd = TicketCommand(account_ref, key, bot.ticket, Action.CANCEL)
                results.append(self._run_locked(cmd))
        return results

    def confirm_build(self, account_ref: str) -> int:
        """Host confirms the current terminal build (after T01 and T11)."""
        build = self._worker(account_ref).health().terminal_build
        self._store.confirm_build(account_ref, build, self._now())
        return build

    def check_time_offset(self, account_ref: str, symbol: str) -> OffsetStatus:
        """Compare the measured server offset with the NY+7 rule (plan §2.6).

        Run while the market is open. A tick that is not within 10 minutes of
        a whole-hour offset gives UNMEASURED. A tick that is stale by close to
        a whole number of hours can give a false MISMATCH; that blocks
        trading, which is the safe side.
        """
        now = self._now()
        tick = self._worker(account_ref).tick(symbol)
        measured = measure_server_offset(tick.time_msc, now)
        now_ms = int(now.timestamp() * 1000)
        residual_ms = tick.time_msc - now_ms - int(measured.total_seconds() * 1000)
        if abs(residual_ms) > OFFSET_MAX_TICK_AGE.total_seconds() * 1000:
            status = OffsetStatus.UNMEASURED
        elif measured == expected_server_offset(now):
            status = OffsetStatus.OK
        else:
            status = OffsetStatus.MISMATCH
        self._offset[account_ref] = status
        self._store.log_event(
            account_ref,
            f"TIME_OFFSET_{status.value}",
            now,
            {"measured_h": measured.total_seconds() / 3600, "residual_ms": residual_ms},
        )
        return status

    def health(self, account_ref: str) -> dict[str, object]:
        account = self._account(account_ref)
        report: dict[str, object] = {
            "account_ref": account_ref,
            "mode": account.mode.value,
            "execution_enabled": account.execution_enabled,
            "stop_on": self._store.stop_on(account_ref),
            "startup_locked": account_ref in self._startup_locked,
            "time_offset": self._offset.get(account_ref, OffsetStatus.UNMEASURED).value,
            "clock_synced": self._clock_synced(),
            "unknown_intents": len(
                self._store.intents_in_states(account_ref, [IntentState.UNKNOWN])
            ),
        }
        if account_ref not in self._workers:
            report["worker"] = "none"
            return report
        try:
            worker = self._workers[account_ref]
            health = worker.health()
            info = worker.account_info()
        except WorkerError as exc:
            report["worker"] = f"{Reason.DISCONNECTED.value}: {exc}"
            return report
        report.update(
            worker="connected" if health.connected else Reason.DISCONNECTED.value,
            trade_allowed=health.trade_allowed,
            terminal_build=health.terminal_build,
            confirmed_build=self._store.confirmed_build(account_ref),
            identity_ok=self._identity_ok(account, info.login, info.server),
            equity=info.equity,
            currency=info.currency,
        )
        return report

    # --- reconcile -------------------------------------------------------

    def reconcile(self, account_ref: str) -> ReconcileReport:
        """Match UNKNOWN/SUBMITTING intents and bot tickets with the broker."""
        account = self._account(account_ref)
        worker = self._worker(account_ref)
        with self._locks[account_ref]:
            return self._reconcile_locked(account, worker)

    def resolve_not_found(self, account_ref: str, intent_id: str) -> CommandResult:
        """Host confirms an UNKNOWN intent never reached the broker.

        Reconcile runs again first; only an intent still not found is closed.
        """
        self.reconcile(account_ref)
        row = self._store.get_intent(intent_id)
        if row is None or row.account_ref != account_ref:
            raise KeyError(intent_id)
        if row.state is not IntentState.UNKNOWN or row.reason != Reason.RECONCILE_NOT_FOUND:
            return CommandResult.from_intent(row)
        row = self._store.update_intent(
            intent_id,
            IntentState.RECONCILED,
            self._now(),
            reason=Reason.HOST_CONFIRMED_NOT_FOUND,
        )
        return CommandResult.from_intent(row)

    def _reconcile_locked(self, account: Account, worker: Worker) -> ReconcileReport:
        ref = account.account_ref
        report = ReconcileReport(ref)
        pending = self._store.intents_in_states(ref, [IntentState.UNKNOWN, IntentState.SUBMITTING])
        history_from = None
        if pending:
            oldest = datetime.fromisoformat(pending[0].created_at) - RECONCILE_HISTORY_MARGIN
            history_from = int((oldest + expected_server_offset(oldest)).timestamp())
        snapshot = worker.snapshot(history_from)

        # NEW is written before the checks and SUBMITTING before any send, so a
        # NEW intent found here (we hold the account lock) was left by a crash
        # and never reached the worker. Close it so the key gives a clear answer.
        for stale in self._store.intents_in_states(ref, [IntentState.NEW]):
            self._store.update_intent(
                stale.intent_id, IntentState.BLOCKED, self._now(), reason=Reason.GATEWAY_RESTARTED
            )
            report.resolved.append(stale.intent_id)

        # Plan §2.6: measure the server offset on every (re)connect.
        try:
            self.check_time_offset(ref, self._config.limits.offset_symbol)
        except WorkerError:
            self._offset[ref] = OffsetStatus.UNMEASURED

        for intent in pending:
            if self._resolve_intent(account, intent, snapshot):
                report.resolved.append(intent.intent_id)
            else:
                report.unresolved.append(intent.intent_id)

        for bot in self._store.active_bot_tickets(ref):
            alive = _find_order(snapshot, bot.ticket) or _find_position(snapshot, bot.ticket)
            if alive is None:
                self._store.deactivate_ticket(ref, bot.ticket)
                report.deactivated_tickets.append(bot.ticket)

        owned = {b.ticket for b in self._store.active_bot_tickets(ref)}
        for order in snapshot.orders:
            if order.magic == account.magic and order.ticket not in owned:
                report.orphan_tickets.append(order.ticket)
        for pos in snapshot.positions:
            if pos.magic == account.magic and pos.identifier not in owned:
                report.orphan_tickets.append(pos.ticket)
        if report.orphan_tickets:
            self._store.log_event(
                ref, "ORPHAN_TICKETS", self._now(), {"tickets": report.orphan_tickets}
            )

        self._startup_locked.discard(ref)
        report.unlocked = True
        self._store.log_event(ref, "RECONCILED", self._now(), asdict(report))
        if self._store.stop_on(ref) and account.execution_enabled:
            # Stop may have been set while locked: its cancels could not run then.
            self._cancel_bot_pendings(ref)
        return report

    def _resolve_intent(
        self, account: Account, intent: IntentRow, snapshot: BrokerSnapshot
    ) -> bool:
        now = self._now()
        if intent.action == Action.OPEN:
            ticket = self._match_open(account, intent, snapshot)
            if ticket is None:
                self._store.update_intent(
                    intent.intent_id, IntentState.UNKNOWN, now, reason=Reason.RECONCILE_NOT_FOUND
                )
                return False
            self._store.update_intent(
                intent.intent_id, IntentState.RECONCILED, now, broker_ticket=ticket
            )
            if _find_order(snapshot, ticket) or _find_position(snapshot, ticket):
                self._store.add_bot_ticket(
                    account.account_ref, ticket, intent.symbol, intent.intent_id, intent.risk_amount
                )
            return True

        request = json.loads(intent.request_json)
        target = intent.target_ticket
        order = _find_order(snapshot, target)
        position = _find_position(snapshot, target)
        if intent.action == Action.MODIFY:
            current = order or position
            applied = (
                current is not None
                and abs(current.sl - request["sl"]) < 1e-9
                and abs(current.tp - request["tp"]) < 1e-9
            )
        elif intent.action == Action.CANCEL:
            applied = order is None
        else:  # CLOSE
            applied = position is None
        if applied and intent.action in (Action.CANCEL, Action.CLOSE):
            self._store.deactivate_ticket(account.account_ref, target)
        if applied and intent.action == Action.MODIFY:
            key = order.ticket if order else position.identifier  # type: ignore[union-attr]
            self._store.set_ticket_risk(account.account_ref, key, intent.risk_amount)
        self._store.update_intent(
            intent.intent_id,
            IntentState.RECONCILED,
            now,
            reason=None if applied else Reason.NOT_APPLIED,
        )
        return True

    def _match_open(
        self, account: Account, intent: IntentRow, snapshot: BrokerSnapshot
    ) -> int | None:
        """Find the broker ticket of an OPEN intent: by comment, else by the
        one-bot-order-per-symbol rule (XM may not keep comments, T11b)."""
        orders = [*snapshot.orders, *snapshot.history_orders]
        for order in orders:
            if order.magic == account.magic and order.comment == intent.comment:
                return order.ticket
        for pos in snapshot.positions:
            if pos.magic == account.magic and pos.comment == intent.comment:
                return pos.identifier
        owned = {b.ticket for b in self._store.active_bot_tickets(account.account_ref)}
        candidates = {
            o.ticket
            for o in snapshot.orders
            if o.magic == account.magic and o.symbol == intent.symbol and o.ticket not in owned
        } | {
            p.identifier
            for p in snapshot.positions
            if p.magic == account.magic and p.symbol == intent.symbol and p.identifier not in owned
        }
        return candidates.pop() if len(candidates) == 1 else None

    # --- the command chain ---------------------------------------------------

    def _run(self, command: Command) -> CommandResult:
        account = self._config.account(command.account_ref)
        reason = self._account_write_reason(account)
        if reason is not None or account is None:
            self._store.log_event(
                command.account_ref,
                "BLOCKED",
                self._now(),
                {"reason": reason, "action": _action_of(command)},
            )
            return CommandResult(state=IntentState.BLOCKED.value, reason=reason)
        with self._locks[account.account_ref]:
            return self._run_locked(command)

    def _run_locked(self, command: Command) -> CommandResult:
        account = self._account(command.account_ref)
        now = self._now()
        intent_id = new_ulid(now)
        symbol = command.symbol if isinstance(command, OpenCommand) else ""
        target = 0 if isinstance(command, OpenCommand) else command.ticket
        row, created = self._store.claim_intent(
            intent_id=intent_id,
            idempotency_key=command.idempotency_key,
            request_hash=_request_hash(command),
            account_ref=account.account_ref,
            action=_action_of(command).value,
            symbol=symbol,
            target_ticket=target,
            comment=comment_for(intent_id),
            request_json=json.dumps(asdict(command), default=str),
            now=now,
        )
        if not created:
            if row.request_hash != _request_hash(command) or row.account_ref != account.account_ref:
                return CommandResult(
                    state=IntentState.BLOCKED.value,
                    intent_id=row.intent_id,
                    reason=Reason.IDEMPOTENCY_CONFLICT,
                    duplicate=True,
                )
            return CommandResult.from_intent(row, duplicate=True)

        try:
            prepared = self._prepare(account, command, row)
        except _Blocked as blocked:
            row = self._store.update_intent(
                row.intent_id, IntentState.BLOCKED, self._now(), reason=blocked.reason
            )
            return CommandResult.from_intent(row)
        except WorkerError:
            row = self._store.update_intent(
                row.intent_id, IntentState.BLOCKED, self._now(), reason=Reason.DISCONNECTED
            )
            return CommandResult.from_intent(row)

        # Write-ahead: the intent is SUBMITTING before anything is sent.
        self._store.update_intent(
            row.intent_id, IntentState.SUBMITTING, self._now(), risk_amount=prepared.risk_amount
        )
        if prepared.counts_as_modify and prepared.bot_ticket is not None:
            self._store.record_modify(account.account_ref, prepared.bot_ticket, self._now())
        return self._send(account, row, prepared)

    def _send(self, account: Account, row: IntentRow, prepared: _Prepared) -> CommandResult:
        worker = self._worker(account.account_ref)
        try:
            result = worker.send(prepared.request)
            if os.environ.get(CRASH_AFTER_SEND_ENV) == "1":  # T06 fault injection only
                os._exit(9)
        except WorkerError as exc:
            state = IntentState.UNKNOWN if exc.may_have_sent else IntentState.REJECTED
            reason = Reason.WORKER_TIMEOUT if exc.may_have_sent else Reason.DISCONNECTED
            row = self._store.update_intent(row.intent_id, state, self._now(), reason=reason)
        else:
            row = self._apply_result(account, row, prepared, result)
        return replace(CommandResult.from_intent(row), sent_to_worker=True)

    def _apply_result(
        self, account: Account, row: IntentRow, prepared: _Prepared, result: SendResult
    ) -> IntentRow:
        now = self._now()
        ref = account.account_ref
        request = prepared.request
        if result.reason is not None:
            return self._store.update_intent(
                row.intent_id,
                IntentState.REJECTED,
                now,
                reason=result.reason,
                retcode=result.retcode,
            )
        if not result.ok:
            return self._store.update_intent(
                row.intent_id,
                IntentState.REJECTED,
                now,
                reason=Reason.BROKER_REJECTED,
                retcode=result.retcode,
            )
        ticket = result.order_ticket or request.ticket
        if request.action is Action.OPEN:
            self._store.add_bot_ticket(
                ref, ticket, request.symbol, row.intent_id, prepared.risk_amount
            )
        elif prepared.bot_ticket is not None and request.action in (Action.CANCEL, Action.CLOSE):
            self._store.deactivate_ticket(ref, prepared.bot_ticket)
        elif prepared.bot_ticket is not None and request.action is Action.MODIFY:
            self._store.set_ticket_risk(ref, prepared.bot_ticket, prepared.risk_amount)
        return self._store.update_intent(
            row.intent_id, IntentState.ACCEPTED, now, retcode=result.retcode, broker_ticket=ticket
        )

    def _prepare(self, account: Account, command: Command, row: IntentRow) -> _Prepared:
        """Run every check for one command; raise _Blocked on the first failure."""
        worker = self._worker(account.account_ref)
        self._check_worker(account, worker)
        snapshot = worker.snapshot()
        if isinstance(command, OpenCommand):
            self._check_risk_gates(account)
            return self._prepare_open(account, worker, snapshot, command, row)
        bot, order, position = self._check_owner(account, snapshot, command.ticket)
        if isinstance(command, ModifyCommand):
            return self._prepare_modify(account, worker, command, bot, order, position)
        if command.action is Action.CANCEL:
            if order is None:
                raise _Blocked(Reason.TICKET_NOT_FOUND)
            request = self._request(account, Action.CANCEL, order.symbol, ticket=order.ticket)
        else:
            if position is None:
                raise _Blocked(Reason.TICKET_NOT_FOUND)
            request = self._request(account, Action.CLOSE, position.symbol, ticket=position.ticket)
        return _Prepared(request, 0.0, bot_ticket=bot.ticket)

    # --- individual checks -------------------------------------------------

    def _account_write_reason(self, account: Account | None) -> Reason | None:
        if account is None:
            return Reason.UNKNOWN_ACCOUNT
        if account.mode is Mode.LIVE:
            return Reason.LIVE_BLOCKED
        if account.mode is Mode.SANDBOX:
            return Reason.SANDBOX_NO_BROKER
        if not account.execution_enabled:
            return Reason.EXECUTION_DISABLED
        if account.account_ref not in self._workers:
            return Reason.DISCONNECTED
        return None

    @staticmethod
    def _identity_ok(account: Account, login: int, server: str) -> bool:
        return login == account.expected_login and server == account.expected_server

    def _check_worker(self, account: Account, worker: Worker) -> None:
        if account.account_ref in self._startup_locked:
            raise _Blocked(Reason.STARTUP_LOCKED)
        health = worker.health()
        if not health.connected:
            raise _Blocked(Reason.DISCONNECTED)
        if health.busy:
            raise _Blocked(Reason.WORKER_BUSY)
        if not health.trade_allowed:
            raise _Blocked(Reason.TERMINAL_TRADE_DISABLED)
        if self._store.confirmed_build(account.account_ref) != health.terminal_build:
            raise _Blocked(Reason.TERMINAL_BUILD_UNCONFIRMED)
        info = worker.account_info()
        if not self._identity_ok(account, info.login, info.server):
            self._store.log_event(account.account_ref, "ACCOUNT_MISMATCH", self._now())
            raise _Blocked(Reason.ACCOUNT_MISMATCH)

    def _check_risk_gates(self, account: Account) -> None:
        """Extra gates for opening or risk-increasing commands only."""
        ref = account.account_ref
        if self._store.stop_on(ref):
            raise _Blocked(Reason.STOP_ACTIVE)
        if self._store.intents_in_states(ref, [IntentState.UNKNOWN]):
            raise _Blocked(Reason.UNRESOLVED_UNKNOWN)
        if not self._clock_synced():
            raise _Blocked(Reason.CLOCK_UNSYNCED)
        if self._offset.get(ref) is OffsetStatus.MISMATCH:
            raise _Blocked(Reason.TIME_OFFSET_MISMATCH)

    def _check_owner(
        self, account: Account, snapshot: BrokerSnapshot, ticket: int
    ) -> tuple[BotTicket, BrokerOrder | None, BrokerPosition | None]:
        """A ticket belongs to the bot iff its magic is ours AND a bot intent
        created it (plan §2.3). Host orders (magic 0) are read-only."""
        order = _find_order(snapshot, ticket)
        position = None if order else _find_position(snapshot, ticket)
        broker_obj: BrokerOrder | BrokerPosition | None = order or position
        if broker_obj is None:
            raise _Blocked(Reason.TICKET_NOT_FOUND)
        key = order.ticket if order else position.identifier  # type: ignore[union-attr]
        bot = self._store.bot_ticket(account.account_ref, key)
        if bot is None or not bot.active or broker_obj.magic != account.magic:
            raise _Blocked(Reason.NOT_OWNER)
        return bot, order, position

    def _check_modify_limit(self, bot: BotTicket) -> None:
        limits = self._config.limits
        if bot.modify_count >= limits.modify_max_count:
            raise _Blocked(Reason.MODIFY_LIMIT)
        if bot.last_modify_at is not None:
            elapsed = self._now() - datetime.fromisoformat(bot.last_modify_at)
            if elapsed < timedelta(seconds=limits.modify_min_interval_s):
                raise _Blocked(Reason.MODIFY_LIMIT)

    def _counter_state(
        self, account: Account, snapshot: BrokerSnapshot, equity: float
    ) -> risk.CounterState:
        ref = account.account_ref
        now = self._now()
        bots = self._store.active_bot_tickets(ref)
        bot_tickets = {b.ticket for b in bots}
        bot_pending = [o for o in snapshot.orders if o.ticket in bot_tickets]
        return risk.CounterState(
            equity=equity,
            day_start_equity=self._store.period_start_equity(ref, "DAY", risk.day_key(now), equity),
            week_start_equity=self._store.period_start_equity(
                ref, "WEEK", risk.week_key(now), equity
            ),
            open_risk=sum(b.risk_amount for b in bots),
            exposure_count=len(snapshot.positions) + len(bot_pending),
        )

    def _prepare_open(
        self,
        account: Account,
        worker: Worker,
        snapshot: BrokerSnapshot,
        cmd: OpenCommand,
        row: IntentRow,
    ) -> _Prepared:
        ref = account.account_ref
        profile = self._config.profile_for(account)
        # One bot order or position per symbol (B2), counting in-flight intents.
        if any(b.symbol == cmd.symbol for b in self._store.active_bot_tickets(ref)):
            raise _Blocked(Reason.DUPLICATE_EXPOSURE)
        in_flight = self._store.intents_in_states(
            ref, [IntentState.SUBMITTING, IntentState.UNKNOWN]
        )
        if any(i.symbol == cmd.symbol and i.intent_id != row.intent_id for i in in_flight):
            raise _Blocked(Reason.DUPLICATE_EXPOSURE)
        broker_items: list[BrokerOrder | BrokerPosition] = [*snapshot.orders, *snapshot.positions]
        if any(o.magic == account.magic and o.symbol == cmd.symbol for o in broker_items):
            raise _Blocked(Reason.DUPLICATE_EXPOSURE)

        if (
            cmd.kind is OrderKind.MARKET
            and profile.max_market_opens is not None
            and self._store.count_market_opens(ref) >= profile.max_market_opens
        ):
            raise _Blocked(Reason.MARKET_OPEN_LIMIT)

        spec = worker.symbol_info(cmd.symbol)
        tick = worker.tick(cmd.symbol)
        self._raise_if(risk.check_volume(cmd.volume, spec, account.max_lot_per_order))
        self._raise_if(risk.check_pending_price(cmd.side, cmd.kind, cmd.price, tick, spec))
        entry = risk.entry_price(cmd.side, cmd.kind, cmd.price, tick)
        self._raise_if(risk.check_stops(cmd.side, entry, cmd.sl, cmd.tp, spec))

        econ = risk.economics(
            worker.calc_profit(cmd.symbol, cmd.side, cmd.volume, entry, cmd.sl),
            worker.calc_profit(cmd.symbol, cmd.side, cmd.volume, entry, cmd.tp),
            cmd.volume,
            profile,
        )
        info = worker.account_info()
        self._raise_if(risk.check_trade_risk(econ, cmd.volume, spec, info.equity, profile))
        margin = worker.calc_margin(cmd.symbol, cmd.side, cmd.volume, entry)
        if margin > info.margin_free:
            raise _Blocked(Reason.MARGIN_INSUFFICIENT)
        state = self._counter_state(account, snapshot, info.equity)
        self._raise_if(risk.check_counters(state, econ.loss, profile))

        request = self._request(
            account,
            Action.OPEN,
            cmd.symbol,
            comment=row.comment,
            side=cmd.side,
            kind=cmd.kind,
            volume=cmd.volume,
            price=cmd.price,
            sl=cmd.sl,
            tp=cmd.tp,
        )
        return _Prepared(request, econ.loss)

    def _prepare_modify(
        self,
        account: Account,
        worker: Worker,
        cmd: ModifyCommand,
        bot: BotTicket,
        order: BrokerOrder | None,
        position: BrokerPosition | None,
    ) -> _Prepared:
        if order is not None:
            side, symbol, volume, ticket = order.side, order.symbol, order.volume, order.ticket
            old_entry, old_sl, is_pending = order.price, order.sl, True
            new_entry = cmd.price or order.price
        elif position is not None:
            side, symbol, volume = position.side, position.symbol, position.volume
            ticket = position.ticket
            old_entry, old_sl, is_pending = position.price_open, position.sl, False
            new_entry = position.price_open
            if cmd.price:
                raise _Blocked(Reason.INVALID_PENDING_PRICE)
        else:  # pragma: no cover - _check_owner guarantees one of them
            raise _Blocked(Reason.TICKET_NOT_FOUND)

        increases = risk.modify_increases_risk(
            side,
            is_pending=is_pending,
            old_entry=old_entry,
            old_sl=old_sl,
            new_entry=new_entry,
            new_sl=cmd.sl,
        )
        if increases:
            self._check_risk_gates(account)
        self._check_modify_limit(bot)

        spec = worker.symbol_info(symbol)
        if order is not None and cmd.price:
            tick = worker.tick(symbol)
            self._raise_if(risk.check_pending_price(side, order.kind, cmd.price, tick, spec))
        self._raise_if(risk.check_stops(side, new_entry, cmd.sl, cmd.tp, spec))

        risk_amount = bot.risk_amount
        if increases:
            profile = self._config.profile_for(account)
            econ = risk.economics(
                worker.calc_profit(symbol, side, volume, new_entry, cmd.sl),
                worker.calc_profit(symbol, side, volume, new_entry, cmd.tp),
                volume,
                profile,
            )
            info = worker.account_info()
            self._raise_if(risk.check_trade_risk(econ, volume, spec, info.equity, profile))
            others = sum(
                b.risk_amount
                for b in self._store.active_bot_tickets(account.account_ref)
                if b.ticket != bot.ticket
            )
            if info.equity <= 0 or (others + econ.loss) / info.equity * 100 > profile.open_risk_pct:
                raise _Blocked(Reason.OPEN_RISK_LIMIT)
            risk_amount = econ.loss

        request = self._request(
            account, Action.MODIFY, symbol, ticket=ticket, price=cmd.price, sl=cmd.sl, tp=cmd.tp
        )
        return _Prepared(request, risk_amount, bot_ticket=bot.ticket, counts_as_modify=True)

    def _request(
        self, account: Account, action: Action, symbol: str, **fields: object
    ) -> OrderRequest:
        limits = self._config.limits
        offset = expected_server_offset(self._now())
        assert account.expected_login is not None and account.expected_server is not None
        return OrderRequest(
            action=action,
            expected_login=account.expected_login,
            expected_server=account.expected_server,
            magic=account.magic,
            symbol=symbol,
            max_lot=account.max_lot_per_order,
            max_quote_age_ms=limits.max_quote_age_ms,
            max_spread_points=limits.max_spread_points,
            deviation_points=limits.deviation_points,
            server_offset_ms=int(offset.total_seconds() * 1000),
            **fields,  # type: ignore[arg-type]
        )

    @staticmethod
    def _raise_if(reason: Reason | None) -> None:
        if reason is not None:
            raise _Blocked(reason)

    def _account(self, account_ref: str) -> Account:
        account = self._config.account(account_ref)
        if account is None:
            raise KeyError(account_ref)
        return account

    def _worker(self, account_ref: str) -> Worker:
        if account_ref not in self._workers:
            raise KeyError(f"no worker for {account_ref}")
        return self._workers[account_ref]
