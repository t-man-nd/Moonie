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
moonie order-check demo1 GOLD     # order_check mẫu, không gửi lệnh
moonie collect demo1 GOLD --tf M15 --from 2022-01-01 --tick-days 3   # Parquet + coverage
moonie replay-check demo1 GOLD    # T13: kho Parquet so với broker; exit 3 nếu lệch
moonie bench demo1 GOLD -n 500    # T14/T15, cần worker (và Gateway nếu đo chặng Gateway)
```
- Báo cáo JSON: `~/moonie-data/reports/`; dữ liệu: `~/moonie-data/raw/`. Tick dừng thu khi vượt `--tick-quota-gb` (mặc định 5).
- `configs/accounts.yaml` (gitignore, quyền 600) sinh từ `accounts/demo.json`: chỉ login/server, không có mật khẩu.
- Dừng: Ctrl+C worker/Gateway. Terminal MT5 vẫn chạy; tắt bằng GUI hoặc `WINEPREFIX=~/.wine-moonie-xmdemo wineserver -k` (tắt mọi thứ trong prefix đó).

## Demo 2 (chỉ đọc, 2026-12-24)
- Copy `C:\MT5\demo1` → `C:\MT5\demo2` trong cùng prefix `~/.wine-moonie-xmdemo`, bỏ `bases/`, `logs/`, `MQL5/Logs/`, `Tester/`, `Config/accounts.dat`, `Config/common.ini`, `Config/terminal.ini` (thông tin đăng nhập của Demo 1).
- `configs/accounts.yaml`: thêm `wine_prefix: ~/.wine-moonie-xmdemo` cho `demo2`. `execution_enabled: false`.
- `moonie worker run demo2` → cổng 18802, tự đăng nhập `demo.json#1`, server `XMGlobal-MT5 2`.

## Test lệnh trên Demo 1 (2026-12-24)
- Điều kiện: worker Demo 1 chạy, AlgoTrading bật trên terminal `C:\MT5\demo1`, risk cap A (`poc_lifecycle` trong `configs/accounts.yaml`).
- `.venv/bin/python scripts/demo_lifecycle.py`: tự bật/tắt Gateway với các cấu hình tạm (spread 5 points, timeout 50 ms) trong `$MOONIE_SCRATCH/moonie-lifecycle/`. Pending đặt cách giá 150 USD; 2 lệnh market 0.01, SL 2 USD, đóng ngay.
- `... scripts/demo_lifecycle.py --only-t06`: Gateway thoát ngay sau khi gửi (`MOONIE_FAULT_CRASH_AFTER_SEND=1`, chỉ dùng cho test).
- `.venv/bin/python scripts/demo_t10.py`: kill -9 terminal Demo 1, đo thời gian kết nối lại.
- Lưu ý: tìm pid terminal bằng `^C:\MT5\demo1\terminal64\.exe /portable`. Dòng lệnh của worker cũng chứa đường dẫn terminal, nên mẫu không có `^` sẽ kill nhầm worker.
- AlgoTrading: terminal XM bật tùy chọn "Disable algorithmic trading when the account has been changed". Worker gắn vào terminal trước và chỉ đăng nhập khi terminal ở tài khoản khác, nên không tự tắt nút.

## Xvfb và soak T16 (2026-12-24)
- Máy chưa có gói `xvfb` (cài cần sudo). Xvfb chạy trong container, dùng chung socket X:
  `docker run -d --name moonie-xvfb --restart unless-stopped --user 1000:1000 -v /tmp/.X11-unix:/tmp/.X11-unix --entrypoint /bin/bash moonie-t20:wine12rc3 -c 'rm -f /tmp/.X99-lock /tmp/.X11-unix/X99; exec Xvfb :99 -screen 0 1280x800x24 -nolisten tcp'`
- Worker trên màn hình ảo: `DISPLAY=:99 setsid nohup .venv/bin/moonie worker run demo1 > ~/moonie-data/soak/worker.out 2>&1 &`
- Gateway: `setsid nohup .venv/bin/moonie gateway serve > ~/moonie-data/soak/gateway.out 2>&1 &`
- Soak: `setsid nohup .venv/bin/python scripts/soak.py --hours 72 > ~/moonie-data/soak/soak.out 2>&1 &` → `~/moonie-data/soak/<start>.jsonl` và `<start>_summary.json`.
- Dừng: xem `docs/poc_v0_0_report.md` §11.

## Soak theo phiên T16 (2026-12-24, quyết định #23)
- Mỗi phiên (giờ Việt Nam): 18:45 bật terminal + worker trên `:99` và Gateway (profile `poc_lifecycle`), 19:00 đặt 1 pending xa giá, 23:00 `moonie session-end demo1` rồi tắt tất cả.
- Chạy nền dưới dạng user service (không chết khi đăng xuất; cần `loginctl enable-linger tnd`, đã bật 2026-12-24):
  `systemd-run --user --unit=moonie-session-soak --collect -p WorkingDirectory=$HOME/Moonie -p StandardOutput=append:$HOME/moonie-data/session_soak/runner.out -p StandardError=append:$HOME/moonie-data/session_soak/runner.out $HOME/Moonie/.venv/bin/python scripts/session_soak.py --dates 2026-12-24,2026-12-26,2026-12-29`
- Không dùng `setsid nohup`: lần chạy đầu (2026-12-24) bị tắt lúc 19:23 khi Host đăng xuất desktop.
- Thử ngay một phiên ngắn: `.venv/bin/python scripts/session_soak.py --now --minutes 5`.
- Kết quả: `~/moonie-data/session_soak/<ngày>_summary.json` (có `pass`), tất cả phiên trong `sessions.json`.
- Dừng runner: `systemctl --user stop moonie-session-soak` (tắt cả Gateway, worker, terminal của nó). Nếu dừng giữa phiên, chạy `moonie session-end demo1` trước khi tắt Gateway.
- Lệnh `session-end`: bật stop, hủy pending của bot, đóng vị thế của bot, đối soát, trả `flat`. Mã thoát 3 nếu chưa sạch. Stop vẫn bật sau đó; phiên sau runner chỉ tắt stop khi đối soát sạch.

## Container T20
- `docker build -t moonie-t20:wine12rc3 docker/t20` (~4 GB, Wine bản giống máy thật).
- Chạy với một **bản sao** prefix (chỉ terminal Demo 1). Mount chỉ đọc: `src/`, `accounts/demo.json`, token; không mount `live.json`. Lệnh đã dùng (`$D` = thư mục chứa bản sao prefix):
  `docker run -d --name moonie-t20 --network host --user 1000:1000 -e EXPECTED_LOGIN=<login Demo 1> -e EXPECTED_SERVER="XMGlobal-MT5 6" -e PORT=18803 -v $D/prefix:/wine -v $PWD/src:/moonie/src:ro -v $PWD/accounts/demo.json:/moonie/accounts/demo.json:ro -v ~/.config/moonie/gateway.token:/run/token:ro -v $D/logs:/logs moonie-t20:wine12rc3`

## Chưa làm
- Đọc kết quả soak theo phiên T16 (sau 2026-12-29).
- Mỗi tài khoản một prefix Wine riêng (đề xuất v0.1, xem report §6).
