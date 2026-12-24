"""T10 on XM Demo 1: kill -9 the MT5 terminal, check that opens are blocked, that
the worker reconnects (attach first) and that reconcile reopens the account.
Run: .venv/bin/python scripts/demo_t10.py  (worker demo1 running, AlgoTrading on)."""

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_lifecycle as d

d.preflight()
cfg = d.config_variant("main")
d.start_gateway(cfg)
out = {}
pid = int(
    subprocess.check_output(["pgrep", "-f", r"^C:\\MT5\\demo1\\terminal64\.exe /portable"]).split()[
        0
    ]
)
out["terminal_pid_before"] = pid
DEMO2 = ["pgrep", "-f", r"^C:\\MT5\\demo2\\terminal64\.exe /portable"]
out["demo2_terminal_pid_before"] = subprocess.run(
    DEMO2, capture_output=True, text=True
).stdout.split()
t_kill = time.monotonic()
os.kill(pid, 9)
time.sleep(3)
out["worker_health_after_kill"] = d.worker(18801, "/health")
out["submit_while_down"] = d.gw(
    "POST",
    "/submit",
    {
        "account_ref": "demo1",
        "idempotency_key": d.key("t10-down"),
        "symbol": "GOLD",
        "side": "BUY",
        "kind": "LIMIT",
        "volume": 0.01,
        "price": 3400.0,
        "sl": 3397.5,
        "tp": 3404.0,
    },
)
# reconcile drives the worker's bounded reconnect (attach first, login only if needed)
attempts = []
for _ in range(40):
    r = httpx.post(f"{d.GATEWAY}/reconcile/demo1", headers=d.H, timeout=150)
    attempts.append({"t_s": round(time.monotonic() - t_kill, 1), "status": r.status_code})
    if r.status_code == 200 and r.json().get("unlocked"):
        out["reconcile"] = r.json()
        break
    time.sleep(3)
out["reconcile_attempts"] = attempts
out["recovery_s"] = round(time.monotonic() - t_kill, 1)
out["worker_health_after"] = d.worker(18801, "/health")
out["gateway_health_after"] = d.gw("GET", "/health/demo1")
out["terminal_pid_after"] = (
    subprocess.check_output(["pgrep", "-f", r"^C:\\MT5\\demo1\\terminal64\.exe /portable"])
    .decode()
    .split()
)
out["demo2_terminal_pid_after"] = subprocess.run(
    DEMO2, capture_output=True, text=True
).stdout.split()
orders, positions = d.bot_items()
out["bot_orders_positions"] = [len(orders), len(positions)]
d.kill_gateway()
p = (
    Path.home()
    / "moonie-data/reports"
    / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_demo1_t10.json")
)
p.write_text(json.dumps(out, indent=2, default=str))
print(json.dumps(out, indent=1, default=str)[:3000])
print("saved", p)
