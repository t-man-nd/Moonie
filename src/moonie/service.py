"""HTTP API of the Gateway: loopback only, bearer token (plan §2, brief 5).

The CLI is the only client in v0.0. Every write carries `account_ref` and an
`idempotency_key`; the Gateway decides, this layer only translates.
"""

import hmac
import os
import secrets
import stat
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from moonie.gateway import Gateway, ModifyCommand, OpenCommand
from moonie.worker_api import OrderKind, Side, WorkerError

TOKEN_ENV = "MOONIE_GATEWAY_TOKEN"
DEFAULT_TOKEN_PATH = Path("~/.config/moonie/gateway.token").expanduser()


def write_new_token(path: Path = DEFAULT_TOKEN_PATH) -> Path:
    """Create a random token file with mode 600 (refuses to overwrite)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(secrets.token_urlsafe(32))
    return path


def read_token(path: Path = DEFAULT_TOKEN_PATH) -> str:
    if value := os.environ.get(TOKEN_ENV):
        return value
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise PermissionError(f"{path} must be mode 600 (is {oct(mode)})")
    return path.read_text().strip()


class Key(BaseModel):
    account_ref: str
    idempotency_key: Annotated[str, Field(min_length=1, max_length=128)]


class SubmitBody(Key):
    symbol: str
    side: Side
    kind: OrderKind
    volume: Annotated[float, Field(gt=0)]
    sl: float
    tp: float
    price: float = 0.0


class ModifyBody(Key):
    ticket: int
    sl: float
    tp: float
    price: float = 0.0


class TicketBody(Key):
    ticket: int


class StopBody(BaseModel):
    on: bool


def create_app(gateway: Gateway, token: str) -> FastAPI:
    app = FastAPI(title="Moonie Gateway v0.0", docs_url=None, redoc_url=None, openapi_url=None)

    def auth(authorization: Annotated[str | None, Header()] = None) -> None:
        supplied = (authorization or "").removeprefix("Bearer ")
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="bad token")

    guarded = [Depends(auth)]

    def known(account_ref: str) -> None:
        try:
            gateway.health(account_ref)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown account") from exc

    @app.get("/health/{account_ref}", dependencies=guarded)
    def health(account_ref: str) -> dict[str, Any]:
        known(account_ref)
        return gateway.health(account_ref)

    @app.post("/submit", dependencies=guarded)
    def submit(body: SubmitBody) -> dict[str, Any]:
        return asdict(gateway.submit(OpenCommand(**body.model_dump())))

    @app.post("/modify", dependencies=guarded)
    def modify(body: ModifyBody) -> dict[str, Any]:
        return asdict(gateway.modify(ModifyCommand(**body.model_dump())))

    @app.post("/cancel", dependencies=guarded)
    def cancel(body: TicketBody) -> dict[str, Any]:
        return asdict(gateway.cancel(body.account_ref, body.idempotency_key, body.ticket))

    @app.post("/close", dependencies=guarded)
    def close(body: TicketBody) -> dict[str, Any]:
        return asdict(gateway.close(body.account_ref, body.idempotency_key, body.ticket))

    @app.post("/reconcile/{account_ref}", dependencies=guarded)
    def reconcile(account_ref: str) -> dict[str, Any]:
        known(account_ref)
        try:
            return asdict(gateway.reconcile(account_ref))
        except WorkerError as exc:  # stays locked; the caller retries
            raise HTTPException(503, f"worker unreachable, still locked: {exc}") from exc

    @app.post("/stop/{account_ref}", dependencies=guarded)
    def stop(account_ref: str, body: StopBody) -> dict[str, Any]:
        known(account_ref)
        results = gateway.set_stop(account_ref, body.on)
        return {"stop_on": body.on, "cancels": [asdict(r) for r in results]}

    @app.post("/session-end/{account_ref}", dependencies=guarded)
    def session_end(account_ref: str) -> dict[str, Any]:
        known(account_ref)
        try:
            return asdict(gateway.session_end(account_ref))
        except WorkerError as exc:
            raise HTTPException(503, f"worker unreachable: {exc}") from exc

    @app.post("/build/{account_ref}/confirm", dependencies=guarded)
    def confirm_build(account_ref: str) -> dict[str, Any]:
        known(account_ref)
        return {"confirmed_build": gateway.confirm_build(account_ref)}

    @app.post("/resolve/{account_ref}/{intent_id}", dependencies=guarded)
    def resolve(account_ref: str, intent_id: str) -> dict[str, Any]:
        known(account_ref)
        try:
            return asdict(gateway.resolve_not_found(account_ref, intent_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown intent") from exc

    return app
