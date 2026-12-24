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

## Thay đổi môi trường phát hiện ngày 2026-12-24
- Wine hiện là **winehq-staging 12.0~rc3** (`wine-12.0-rc3 (Staging)`, gói `winehq-staging`), không còn winehq-stable 11.0. Host quyết **giữ bản này** (2026-12-24). Mọi kết quả POC từ đây đo trên bản RC; nếu gặp lỗi Wine thì thử lại trên stable.
- Lần đầu chạy Wine mới, prefix `~/.wine-moonie-xmdemo` được Wine tự cập nhật; Windows Python 3.12.10 + `MetaTrader5` 5.0.6231 vẫn import được.
- Host đã cài XM MT5 vào prefix mặc định `~/.wine` (09:35, đăng nhập Demo 1). Prefix `~/.mt5` cũng có. **Moonie không dùng hai prefix này.**

## MT5 terminal cho Moonie (2026-12-24)
- Host chọn: copy terminal sang prefix Moonie, chạy portable. Nguồn `~/.wine/drive_c/Program Files/XM Global MT5/`, đích `C:\MT5\demo1` trong `~/.wine-moonie-xmdemo`.
  - Bỏ qua khi copy: `Bases/` (793 MB cache, terminal tự tải lại), `logs/`, `MQL5/Logs/`, `uninstall.exe`, `Config/accounts.dat` (đăng nhập đã lưu; worker tự đăng nhập).
- Build: **6416**. Worker gọi `initialize(path=C:\MT5\demo1\terminal64.exe, portable=True, ...)`: thành công, login/server khớp `accounts/demo.json#0`, server `XMGlobal-MT5 6`, Demo, 1:100, USD, số dư 100 USD.
- `trade_allowed=False`: nút AlgoTrading trong terminal này **đang tắt** → worker chỉ đọc.
- Lưu ý khi chạy bằng script: terminal kế thừa stdout của tiến trình mở nó; không pipe output của `wine` qua `tail`/`grep` (sẽ treo). Ghi ra file.

## Chạy worker và Gateway
```
moonie token init                 # một lần; ~/.config/moonie/gateway.token (600)
moonie worker run demo1           # chạy foreground; log: ~/moonie-data/logs/worker-demo1.log
moonie worker command demo1       # chỉ in lệnh wine sẽ chạy
moonie probe demo1 GOLD           # T11 chỉ đọc; lưu ~/moonie-data/snapshots/symbol_info/
moonie gateway serve              # reconcile rồi nghe 127.0.0.1:18800
```
- `configs/accounts.yaml` (gitignore, quyền 600) sinh từ `accounts/demo.json`: chỉ login/server, không có mật khẩu.
- Dừng: Ctrl+C worker/Gateway. Terminal MT5 vẫn chạy; tắt bằng GUI hoặc `WINEPREFIX=~/.wine-moonie-xmdemo wineserver -k` (tắt mọi thứ trong prefix đó).

## Chưa làm
- Host bật AlgoTrading trong terminal `C:\\MT5\\demo1`, rồi `moonie gateway serve` + `moonie build-confirm demo1`.
- Prefix + terminal riêng cho Demo 2 (B11).
