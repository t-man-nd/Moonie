"""Plan §4: the schema blocks unsafe configurations at load time (T02, T17)."""

from pathlib import Path
from typing import Any

import pytest
from conftest import config_data
from pydantic import ValidationError

from moonie.config import MoonieConfig, load_config
from moonie.secret_ref import SecretRefError, parse_secret_ref

REPO = Path(__file__).resolve().parents[1]


def with_account(index: int, **changes: Any) -> dict[str, Any]:
    data = config_data()
    data["accounts"][index] = {**data["accounts"][index], **changes}
    return data


def test_example_config_is_valid() -> None:
    config = load_config(REPO / "configs" / "accounts.example.yaml")
    executing = [a.account_ref for a in config.accounts if a.execution_enabled]
    assert executing == ["demo1"]


def test_live_cannot_enable_execution() -> None:
    with pytest.raises(ValidationError, match="LIVE execution is disabled"):
        MoonieConfig.model_validate(with_account(3, execution_enabled=True))


def test_live_json_is_rejected_without_opening_it() -> None:  # T17
    with pytest.raises(ValidationError, match="forbidden"):
        MoonieConfig.model_validate(with_account(3, secret_ref="accounts/live.json#0"))
    with pytest.raises(SecretRefError):
        parse_secret_ref("/somewhere/else/live.json#0")


def test_sandbox_has_no_broker_path() -> None:
    with pytest.raises(ValidationError, match="SANDBOX"):
        MoonieConfig.model_validate(with_account(2, worker_url="http://127.0.0.1:18899"))


def test_only_demo1_may_execute() -> None:
    with pytest.raises(ValidationError, match=r"only accounts/demo\.json#0"):
        MoonieConfig.model_validate(with_account(1, execution_enabled=True))


def test_magic_unique_and_nonzero() -> None:
    with pytest.raises(ValidationError, match="magic must be unique"):
        MoonieConfig.model_validate(with_account(1, magic=26120001))
    with pytest.raises(ValidationError):
        MoonieConfig.model_validate(with_account(0, magic=0))


def test_lot_cap_at_most_0_01() -> None:  # C2
    with pytest.raises(ValidationError, match=r"0\.01"):
        MoonieConfig.model_validate(with_account(0, max_lot_per_order=0.02))


def test_worker_must_be_loopback() -> None:
    with pytest.raises(ValidationError, match="loopback"):
        MoonieConfig.model_validate(with_account(0, worker_url="http://192.168.1.5:18801"))


def test_gateway_must_bind_loopback() -> None:
    with pytest.raises(ValidationError, match="loopback"):
        MoonieConfig.model_validate(config_data(gateway={"host": "0.0.0.0"}))


def test_secret_ref_format() -> None:
    assert parse_secret_ref("accounts/demo.json#2")[1] == 2
    for bad in ("accounts/demo.json", "accounts/other.json#0", "../accounts/demo.json#0"):
        with pytest.raises(SecretRefError):
            parse_secret_ref(bad)
