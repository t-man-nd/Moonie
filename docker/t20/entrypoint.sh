#!/bin/bash
# Xvfb display, then the worker (same arguments as `moonie worker command demo1`).
set -euo pipefail
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99  # stale lock after a container restart
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
export DISPLAY=:99
sleep 2
exec wine 'C:\Python312\python.exe' -m moonie.mt5_worker \
  --terminal 'C:\MT5\demo1\terminal64.exe' \
  --secret-ref 'accounts/demo.json#0' \
  --repo 'Z:\moonie' \
  --expected-login "$EXPECTED_LOGIN" \
  --expected-server "$EXPECTED_SERVER" \
  --port "${PORT:-18803}" \
  --token-file 'Z:\run\token' \
  --log-file 'Z:\logs\worker.log'
