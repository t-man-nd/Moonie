"""Gateway-side client for a real mt5_worker (implements `worker_api.Worker`).

Error mapping (plan §2.3):
- connection refused / worker says DISCONNECTED or BUSY → nothing was sent.
- timeout or AMBIGUOUS on `send` → may have reached MT5 → Gateway marks UNKNOWN.
"""

from typing import Any

import httpx

from moonie.wire import from_wire, to_wire
from moonie.worker_api import (
    AccountInfo,
    BrokerSnapshot,
    OrderRequest,
    SendResult,
    Side,
    SymbolSpec,
    Tick,
    WorkerError,
    WorkerHealth,
    WorkerTimeout,
)


class HttpWorker:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout_s,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _call(self, method: str, path: str, *, write: bool = False, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            if write:
                raise WorkerTimeout(str(exc)) from exc
            raise WorkerError(f"timeout: {exc}", may_have_sent=False) from exc
        except httpx.TransportError as exc:
            # Connect errors happen before the request is sent; a broken
            # connection after sending a write is ambiguous.
            sent = write and not isinstance(exc, httpx.ConnectError)
            raise WorkerError(f"transport: {exc}", may_have_sent=sent) from exc
        if response.status_code == 200:
            return response.json()
        try:
            body = response.json()
        except ValueError:
            body = {}
        may_have_sent = bool(body.get("may_have_sent", write and response.status_code >= 500))
        if response.status_code == 401:
            may_have_sent = False
        raise WorkerError(
            f"{response.status_code} {body.get('error', '')} {body.get('detail', '')}".strip(),
            may_have_sent=may_have_sent,
        )

    def health(self) -> WorkerHealth:
        return from_wire(WorkerHealth, self._call("GET", "/health"))

    def account_info(self) -> AccountInfo:
        return from_wire(AccountInfo, self._call("GET", "/account"))

    def symbol_info(self, symbol: str) -> SymbolSpec:
        return from_wire(SymbolSpec, self._call("GET", f"/symbol/{symbol}"))

    def symbol_raw(self, symbol: str) -> dict[str, Any]:
        data: dict[str, Any] = self._call("GET", f"/symbol_raw/{symbol}")
        return data

    def tick(self, symbol: str) -> Tick:
        return from_wire(Tick, self._call("GET", f"/tick/{symbol}"))

    def calc_profit(
        self, symbol: str, side: Side, volume: float, price_open: float, price_close: float
    ) -> float:
        body = {
            "symbol": symbol,
            "side": side.value,
            "volume": volume,
            "price_open": price_open,
            "price_close": price_close,
        }
        return float(self._call("POST", "/calc_profit", json=body))

    def calc_margin(self, symbol: str, side: Side, volume: float, price: float) -> float:
        body = {"symbol": symbol, "side": side.value, "volume": volume, "price": price}
        return float(self._call("POST", "/calc_margin", json=body))

    def snapshot(self, history_from_server_s: int | None = None) -> BrokerSnapshot:
        params = {} if history_from_server_s is None else {"history_from": history_from_server_s}
        return from_wire(BrokerSnapshot, self._call("GET", "/snapshot", params=params))

    def bars(self, symbol: str, timeframe: int, from_s: int, to_s: int) -> list[dict[str, Any]]:
        params = {"timeframe": timeframe, "from": from_s, "to": to_s}
        data: list[dict[str, Any]] = self._call("GET", f"/bars/{symbol}", params=params)
        return data

    def ticks(self, symbol: str, from_s: int, to_s: int) -> list[dict[str, Any]]:
        data: list[dict[str, Any]] = self._call(
            "GET", f"/ticks/{symbol}", params={"from": from_s, "to": to_s}
        )
        return data

    def send(self, request: OrderRequest) -> SendResult:
        return from_wire(SendResult, self._call("POST", "/send", write=True, json=to_wire(request)))

    def check(self, request: OrderRequest) -> dict[str, Any]:
        """Read-only order_check; nothing is sent to the broker."""
        data: dict[str, Any] = self._call("POST", "/check", json=to_wire(request))
        return data
