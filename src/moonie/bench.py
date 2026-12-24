"""Read-only benchmarks (T14 latency, T15 resources). No orders are sent."""

import statistics
import time
from collections.abc import Callable
from typing import Any

import httpx
import psutil


def percentiles(samples_ms: list[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)

    def pick(q: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 2)

    return {
        "n": len(ordered),
        "p50": pick(0.50),
        "p95": pick(0.95),
        "p99": pick(0.99),
        "max": round(ordered[-1], 2),
        "mean": round(statistics.fmean(ordered), 2),
    }


def time_calls(fn: Callable[[], Any], n: int, pause_s: float = 0.0) -> dict[str, float]:
    fn()  # warm up (connection, symbol_select)
    samples = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
        if pause_s:
            time.sleep(pause_s)
    return percentiles(samples)


def latency(
    worker_url: str,
    gateway_url: str | None,
    account_ref: str,
    symbol: str,
    token: str,
    n: int,
) -> dict[str, Any]:
    """T14 read paths: Linux → worker (HTTP) → MT5 and back; Linux → Gateway → worker."""
    headers = {"Authorization": f"Bearer {token}"}
    out: dict[str, Any] = {"n": n, "symbol": symbol}
    with httpx.Client(base_url=worker_url, headers=headers, timeout=10) as w:
        out["worker_health_ms"] = time_calls(lambda: w.get("/health").raise_for_status(), n)
        out["worker_tick_ms"] = time_calls(lambda: w.get(f"/tick/{symbol}").raise_for_status(), n)
        out["worker_symbol_ms"] = time_calls(
            lambda: w.get(f"/symbol/{symbol}").raise_for_status(), n
        )
        out["worker_snapshot_ms"] = time_calls(lambda: w.get("/snapshot").raise_for_status(), n)
    if gateway_url:
        with httpx.Client(base_url=gateway_url, headers=headers, timeout=10) as g:
            try:
                g.get(f"/health/{account_ref}").raise_for_status()
            except httpx.HTTPError as exc:
                out["gateway_health_ms"] = f"unreachable: {exc}"
            else:
                out["gateway_health_ms"] = time_calls(
                    lambda: g.get(f"/health/{account_ref}").raise_for_status(), n
                )
    return out


def _matches(proc: psutil.Process, needles: tuple[str, ...]) -> bool:
    try:
        cmd = " ".join(proc.cmdline())
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return any(n in cmd for n in needles)


def resources(groups: dict[str, tuple[str, ...]], seconds: float) -> dict[str, Any]:
    """T15: CPU% (averaged over `seconds`) and RSS of each process group."""
    procs: dict[str, list[psutil.Process]] = {name: [] for name in groups}
    for proc in psutil.process_iter():
        for name, needles in groups.items():
            if _matches(proc, needles):
                procs[name].append(proc)
                proc.cpu_percent(None)  # start the measuring window
    time.sleep(seconds)
    out: dict[str, Any] = {"window_s": seconds}
    for name, members in procs.items():
        cpu = rss = 0.0
        alive = 0
        for proc in members:
            try:
                cpu += proc.cpu_percent(None)
                rss += proc.memory_info().rss
                alive += 1
            except psutil.NoSuchProcess:
                continue
        out[name] = {"processes": alive, "cpu_pct": round(cpu, 1), "rss_mib": round(rss / 2**20)}
    out["total_rss_mib"] = sum(v["rss_mib"] for v in out.values() if isinstance(v, dict))
    vm = psutil.virtual_memory()
    out["machine"] = {
        "cpus": psutil.cpu_count(),
        "ram_total_gib": round(vm.total / 2**30, 1),
        "ram_available_gib": round(vm.available / 2**30, 1),
    }
    return out
