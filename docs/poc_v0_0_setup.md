# POC v0.0 — Ghi nhận cài đặt thực tế

## Host
- Ubuntu 22.04 (jammy). `/` = sda1 (168G), `/home` = sda2 (769G), cùng ổ vật lý.

## Wine (2026-12-11)
- WineHQ stable từ repo dl.winehq.org (`winehq-stable`), `wine --version` = **wine-11.0**, `/usr/bin/wine`.
- Prefix riêng cho XM Demo: `~/.wine-moonie-xmdemo`, `WINEARCH=win64`, `cmd /c ver` = Windows 10.0.19045.

## Windows Python trong prefix
- Installer: `python-3.12.10-amd64.exe` từ python.org,
  sha256 `67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb`.
- Cài silent: `/quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=0 TargetDir=C:\Python312`.
- `pip freeze`: `metatrader5==5.0.6231`, `numpy==2.5.5`. `import MetaTrader5` OK.

Dùng prefix:
```
export WINEPREFIX=$HOME/.wine-moonie-xmdemo WINEDEBUG=-all
wine 'C:\Python312\python.exe' ...
```

## Môi trường dev Linux (2026-12-24)
- Python 3.12.16 qua `uv` 0.13.14 trong `.venv`; gói theo `requirements.lock`.
- Package `moonie` cài dạng editable để có lệnh `moonie`:
```
uv venv --python 3.12 .venv
uv pip sync --python .venv/bin/python requirements.lock
uv pip install --python .venv/bin/python -e . --no-deps
```
- Kiểm tra (giống CI `.github/workflows/test.yml`, không cần MT5, không cần secret):
```
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
.venv/bin/mypy
.venv/bin/pytest
```
- Lệnh chạy được ngay: `moonie config check configs/accounts.example.yaml`, `moonie time`, `moonie token init`.
- Các lệnh gọi Gateway (`health`, `submit`, …) cần Gateway chạy cùng worker thật: bước 3.

## Chưa làm
- MT5 terminal của XM trong prefix trên (cần GUI + đăng nhập Demo); ghi build từ `terminal_info()`.
- `mt5.initialize()` + `account_info()` từ Windows Python.
