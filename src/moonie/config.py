"""Account and gateway configuration schema (plan §4).

The schema rejects unsafe configurations when the file is loaded, before
any component starts:

- LIVE never has execution enabled and never references `live.json`.
- SANDBOX has no broker worker and no execution.
- In v0.0 only Demo 1 (`accounts/demo.json#0`) may have execution enabled.
- `magic` is non-zero and unique; `max_lot_per_order` ≤ 0.01 (C2).
"""

from enum import StrEnum
from ipaddress import ip_address
from pathlib import Path, PurePosixPath
from typing import Annotated, Self
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

V0_0_MAX_LOT_CAP = 0.01
EXECUTION_SECRET_REF_V0_0 = "accounts/demo.json#0"
ALLOWED_SECRET_FILES = frozenset({"demo.json", "sandbox.json"})
FORBIDDEN_SECRET_FILES = frozenset({"live.json"})


class Mode(StrEnum):
    SANDBOX = "SANDBOX"
    DEMO = "DEMO"
    LIVE = "LIVE"


class SecretRefError(ValueError):
    """Raised for a secret reference that must never be opened."""


def parse_secret_ref(ref: str) -> tuple[PurePosixPath, int]:
    """Split `accounts/<file>.json#<index>` and refuse forbidden files.

    Only the reference is checked; the file itself is never opened here.
    """
    path_part, sep, index_part = ref.partition("#")
    path = PurePosixPath(path_part)
    if path.name in FORBIDDEN_SECRET_FILES:
        raise SecretRefError(f"secret file '{path.name}' is forbidden in v0.0")
    if not sep or not index_part.isdigit():
        raise SecretRefError("secret_ref must look like 'accounts/<file>.json#<index>'")
    if path.parent != PurePosixPath("accounts") or path.name not in ALLOWED_SECRET_FILES:
        raise SecretRefError(f"secret_ref must point to accounts/{sorted(ALLOWED_SECRET_FILES)}")
    return path, int(index_part)


class RiskProfile(BaseModel):
    """Per-profile limits (idea_v2 §11). Percentages are of equity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    risk_per_trade_pct: Annotated[float, Field(gt=0, le=5)]
    daily_loss_pct: Annotated[float, Field(gt=0, le=20)]
    weekly_loss_pct: Annotated[float, Field(gt=0, le=40)]
    open_risk_pct: Annotated[float, Field(gt=0, le=20)]
    max_positions: Annotated[int, Field(ge=1, le=20)]
    min_net_rr: Annotated[float, Field(ge=1.0)] = 1.5
    commission_per_lot: Annotated[float, Field(ge=0)] = 0.0  # TBD/POC: measure on XM


class Account(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    account_ref: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,32}$")]
    mode: Mode
    broker: str = "XM"
    expected_login: int | None = None
    expected_server: str | None = None
    terminal_path: str | None = None
    secret_ref: str | None = None
    execution_enabled: bool = False
    magic: Annotated[int, Field(gt=0, lt=2**31)]
    max_lot_per_order: Annotated[float, Field(gt=0)]
    risk_profile: str
    worker_url: str | None = None
    purpose: str = ""

    @field_validator("secret_ref")
    @classmethod
    def _secret_ref_allowed(cls, value: str | None) -> str | None:
        if value is not None:
            parse_secret_ref(value)
        return value

    @field_validator("worker_url")
    @classmethod
    def _worker_on_loopback(cls, value: str | None) -> str | None:
        if value is None:
            return value
        parsed = urlparse(value)
        if parsed.scheme != "http" or parsed.hostname is None:
            raise ValueError("worker_url must be http://127.0.0.1:<port>")
        if not ip_address(parsed.hostname).is_loopback:
            raise ValueError("worker_url must be on the loopback interface")
        return value

    @field_validator("max_lot_per_order")
    @classmethod
    def _lot_cap(cls, value: float) -> float:
        if value > V0_0_MAX_LOT_CAP:
            raise ValueError(f"max_lot_per_order must be ≤ {V0_0_MAX_LOT_CAP} in v0.0")
        return value

    @model_validator(mode="after")
    def _mode_rules(self) -> Self:
        if self.mode is Mode.LIVE and self.execution_enabled:
            raise ValueError("LIVE execution is disabled in v0.0")
        sandbox_has_broker = self.execution_enabled or self.worker_url or self.secret_ref
        if self.mode is Mode.SANDBOX and sandbox_has_broker:
            raise ValueError("SANDBOX is simulation-only: no worker, secret or execution")
        if self.mode is Mode.DEMO:
            missing = [
                name
                for name in ("expected_login", "expected_server", "secret_ref", "worker_url")
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"DEMO account needs {missing}")
        if self.execution_enabled and self.secret_ref != EXECUTION_SECRET_REF_V0_0:
            raise ValueError(f"v0.0: only {EXECUTION_SECRET_REF_V0_0} (Demo 1) may execute")
        return self


class Limits(BaseModel):
    """Gateway thresholds (plan §6, PROPOSED until the first benchmark)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_quote_age_ms: Annotated[int, Field(gt=0)] = 10_000
    max_spread_points: Annotated[int, Field(gt=0)] = 100  # TBD/POC after T11
    deviation_points: Annotated[int, Field(ge=0)] = 20  # TBD/POC after T11
    worker_timeout_s: Annotated[float, Field(gt=0, le=60)] = 10.0
    modify_max_count: Annotated[int, Field(ge=1)] = 3
    modify_min_interval_s: Annotated[int, Field(ge=0)] = 60


class GatewaySettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    host: str = "127.0.0.1"
    port: Annotated[int, Field(gt=0, lt=65536)] = 18800
    state_db: str = "~/moonie-data/state/gateway.sqlite"

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if not ip_address(value).is_loopback:
            raise ValueError("Gateway must bind to a loopback address in v0.0")
        return value


class MoonieConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = 1
    gateway: GatewaySettings = GatewaySettings()
    limits: Limits = Limits()
    risk_profiles: dict[str, RiskProfile]
    accounts: list[Account]

    @model_validator(mode="after")
    def _cross_checks(self) -> Self:
        refs = [a.account_ref for a in self.accounts]
        if len(refs) != len(set(refs)):
            raise ValueError("account_ref must be unique")
        magics = [a.magic for a in self.accounts]
        if len(magics) != len(set(magics)):
            raise ValueError("magic must be unique per account")
        secret_refs = [a.secret_ref for a in self.accounts if a.secret_ref]
        if len(secret_refs) != len(set(secret_refs)):
            raise ValueError("secret_ref must be unique per account")
        for account in self.accounts:
            if account.risk_profile not in self.risk_profiles:
                raise ValueError(f"{account.account_ref}: unknown risk_profile")
        return self

    def account(self, account_ref: str) -> Account | None:
        return next((a for a in self.accounts if a.account_ref == account_ref), None)

    def profile_for(self, account: Account) -> RiskProfile:
        return self.risk_profiles[account.risk_profile]


def load_config(path: Path) -> MoonieConfig:
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    return MoonieConfig.model_validate(data)
