"""HTTP service + CLI through their normal entry points (FakeWorker behind)."""

import json
import os
import stat
from pathlib import Path

import pytest
from conftest import Env
from fastapi.testclient import TestClient

from moonie.cli import main
from moonie.service import create_app, read_token, write_new_token

TOKEN = "test-token"
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(env: Env) -> TestClient:
    app = create_app(env.gateway, TOKEN)
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def run(
    argv: list[str], client: TestClient, capsys: pytest.CaptureFixture[str]
) -> tuple[int, object]:
    code = main(argv, client=client)
    out = capsys.readouterr().out
    return code, json.loads(out) if out.strip() else None


def test_bad_token_rejected(env: Env) -> None:
    app = create_app(env.gateway, TOKEN)
    response = TestClient(app).get("/health/demo1", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


def test_cli_pending_lifecycle(client: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    code, body = run(
        [
            "submit",
            "demo1",
            "k1",
            "GOLD",
            "BUY",
            "LIMIT",
            "0.01",
            "--price",
            "3900",
            "--sl",
            "3890",
            "--tp",
            "3930",
        ],
        client,
        capsys,
    )
    assert code == 0 and body["state"] == "ACCEPTED"  # type: ignore[index]
    ticket = str(body["broker_ticket"])  # type: ignore[index]
    code, body = run(["cancel", "demo1", "k2", ticket], client, capsys)
    assert code == 0 and body["state"] == "ACCEPTED"  # type: ignore[index]


def test_cli_blocked_exit_code(client: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    code, body = run(
        ["submit", "live", "k1", "GOLD", "BUY", "MARKET", "0.01", "--sl", "3990", "--tp", "4020"],
        client,
        capsys,
    )
    assert code == 3 and body["reason"] == "LIVE_BLOCKED"  # type: ignore[index]


def test_cli_stop_and_health(client: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["stop", "demo1", "on"], client, capsys)[0] == 0
    code, body = run(["health", "demo1"], client, capsys)
    assert code == 0 and body["stop_on"] is True  # type: ignore[index]
    assert run(["health", "nobody"], client, capsys)[0] == 1


def test_cli_config_check(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config", "check", str(REPO / "configs" / "accounts.example.yaml")]) == 0
    assert "demo1" in capsys.readouterr().out


def test_cli_time_shows_vietnam(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["time", "--utc", "2026-07-15T00:00:00+00:00"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["server_offset_h"] == 3.0
    assert out["vietnam"] == "2026-07-15 07:00:00 (giờ VN)"


def test_token_file_mode_600(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MOONIE_GATEWAY_TOKEN", raising=False)
    path = write_new_token(tmp_path / "gateway.token")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert len(read_token(path)) > 20
    os.chmod(path, 0o644)
    with pytest.raises(PermissionError):
        read_token(path)
    with pytest.raises(FileExistsError):
        write_new_token(path)


def test_reconcile_with_worker_down_is_503(env: Env, client: TestClient) -> None:
    """Seen on XM Demo during T10: the terminal was restarting and reconcile gave 500."""
    env.demo1.connected = False
    response = client.post("/reconcile/demo1")
    assert response.status_code == 503 and "still locked" in response.json()["detail"]


def test_cli_session_end(client: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    run(["reconcile", "demo1"], client, capsys)
    code, body = run(["session-end", "demo1"], client, capsys)
    assert code == 0 and body["flat"] is True  # type: ignore[index]
    code, body = run(["health", "demo1"], client, capsys)
    assert body["stop_on"] is True  # type: ignore[index]
