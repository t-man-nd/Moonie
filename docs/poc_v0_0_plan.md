# Moonie v0.0 — Phương án POC (trước khi viết code)

Trạng thái: **PROPOSED — chờ Host duyệt.** Chưa có code, chưa có kết quả đo.
Tham chiếu: `docs/v0.0.txt` (brief), `docs/idea_v2.txt`, `docs/AGENTS.md` (quy ước REQUIRED/PROPOSED/TBD/POC).

## 0. Hiện trạng máy đích (đo ngày 2026-12-11)

| Mục | Giá trị | Ghi chú |
|---|---|---|
| OS | Ubuntu 22.04.5 LTS | khớp REQUIRED |
| CPU / RAM | 12 luồng / 15 GiB (≈10 GiB khả dụng lúc đo) | |
| Disk `/` | 168 GB, trống 147 GB | HDD ngoài: chưa kiểm tra |
| Python hệ thống | 3.10.12, **không có pip/venv** (thiếu `python3-venv`) | 3.10 đã EOL 10/2026 |
| Docker | 29.10.2 | không dùng trong v0.0, xem mục 2.4 |
| Wine / MT5 | Wine 11.0 + Windows Python 3.12.10 + `MetaTrader5` 5.0.6231 đã cài; MT5 terminal chưa cài | xem `poc_v0_0_setup.md` |

## 1. Mục tiêu POC

Chứng minh bằng đo đạc: (a) MT5 chạy ổn trên Ubuntu qua Wine, (b) lấy được dữ liệu và metadata GOLD từ XM Demo, (c) vòng đời lệnh Demo an toàn: đúng tài khoản, không gửi trùng, phục hồi sau lỗi, stop hoạt động. Không làm chiến lược, Web UI, AI hoặc Live execution.

## 2. Kiến trúc đề xuất

```
 Linux native (Python 3.12 venv)                     Wine prefix riêng (Windows Python + MT5)
┌──────────────────────────────────────────┐        ┌──────────────────────────────────┐
│ moonie CLI ──HTTP+token──▶ Gateway service│──HTTP──▶ mt5_worker (adapter mỏng)        │
│                           - account/mode  │ 127.0.0.1  - gọi MetaTrader5 package      │
│                           - intent store  │ + token    - kiểm tra login trước mỗi lệnh│
│                             (SQLite WAL)  │        │   ghi                            │
│                           - idempotency   │        │        │                         │
│                           - stop lock     │        │        ▼                         │
│                           - pre-checks    │        │   terminal64.exe (XM Demo)       │
│                           - reconcile     │        └──────────────────────────────────┘
│ collector ──▶ raw Parquet + snapshot JSON │
└──────────────────────────────────────────┘
```

### 2.1 Vì sao tách Gateway (Linux) và mt5_worker (Wine)
- Gói `MetaTrader5` chỉ chạy trên Windows Python. Toàn bộ logic an toàn đặt ở **Gateway trên Linux**: định danh tài khoản, quyền theo mode, idempotency, stop, pre-check, reconcile. Phần này test được bằng pytest với `FakeWorker`, không phụ thuộc Wine.
- `mt5_worker` chỉ dịch request JSON sang lệnh gọi MT5 và **không tự quyết định**. Lớp phòng thủ thứ hai: trước mỗi lệnh ghi, worker so sánh `account_info().login/server` với giá trị được cấu hình lúc khởi động và từ chối nếu lệch.
- Worker chỉ dùng thư viện chuẩn (`http.server`) cộng `MetaTrader5`/`numpy`. Môi trường Windows Python ít gói, ít chỗ hỏng.
- Phương án dự phòng (Windows host/VM hoặc EA MQL5) chỉ cần thay worker, giữ nguyên Gateway và test.
- "Chỉ gateway gửi lệnh" vẫn đúng: worker là một phần nội bộ của gateway, chỉ nghe `127.0.0.1` và chỉ nhận request có token của Gateway.

### 2.1b Kết nối MT5 và kênh đẩy giá
Theo `docs/proposal/mt5_connection_linux.md` (APPROVED 2026-12-11):
- Worker tự đăng nhập (`initialize(path, login, password, server, timeout)`), kiểm tra login/server, giữ một phiên suốt vòng đời, tự kết nối lại có giới hạn.
- Kênh đẩy giá worker → Linux (127.0.0.1 + token) có trong v0.0; kênh lệnh vẫn HTTP qua Gateway.

### 2.2 Interface Gateway (theo brief mục 3)
`health`, `account_identity`, `symbol_info(symbol)`, `bars(symbol, tf, from, to)`, `ticks(symbol, from, to)`, `submit(intent)`, `modify_pending`, `cancel_pending`, `close_position`, `reconcile()`, `stop(on/off)`.
Mọi lệnh ghi đều kèm `account_ref`, `mode` và `idempotency_key`.

### 2.3 Intent và chống gửi trùng
- Trạng thái intent: `NEW → SUBMITTING → ACCEPTED | REJECTED | UNKNOWN → RECONCILED`. Ghi vào SQLite (WAL, transaction) **trước** khi gửi sang worker (write-ahead).
- `idempotency_key` là UNIQUE: request thứ hai cùng key nhận lại kết quả/trạng thái của intent cũ, không gửi lần hai.
- Gắn khóa intent ngắn vào `comment` cùng `magic` của lệnh MT5 để đối soát sau timeout/crash. **TBD/POC:** XM có giữ nguyên `comment` không. Nếu không giữ, đối soát theo `magic` + symbol + volume + giá + thời gian và ghi rõ giới hạn.
- Timeout → `UNKNOWN` → chặn gửi mọi lệnh mở mới đến khi `reconcile()` xác định được kết quả.
- Khởi động lại: lock mặc định bật, đối soát orders/deals/positions xong mới mở quyền. Stop và bộ đếm risk được giữ qua restart, không tự mở khóa.

### 2.4 Docker
Không dùng trong v0.0. Gateway, worker và CLI chạy native (systemd user service ở bước soak test). Docker áp dụng từ v0.1 cho web/backend. Khi đó Gateway nghe trên IP bridge Docker, có token và có firewall (như đã thống nhất).

## 3. Phiên bản và cài đặt (chốt sau khi cài thật)

| Thành phần | Đề xuất | Cách chốt |
|---|---|---|
| Python Linux | 3.12, cài bằng `uv` vào `.venv` (không cần sudo) | ghi `uv.lock`/`requirements.lock` |
| Gói Linux v0.0 | pydantic, pydantic-settings, PyYAML, numpy, pandas, pyarrow, fastapi, uvicorn, httpx, psutil, pytest, ruff, mypy | tập con của `requirements.txt` |
| Wine | WineHQ stable từ repo winehq (cần sudo) | ghi `wine --version` |
| Windows Python trong Wine | 3.11 hoặc 3.12 bản amd64, phiên bản có wheel `MetaTrader5` | ghi `pip freeze` của prefix |
| MT5 terminal | bản cài từ XM, prefix Wine riêng cho mỗi tài khoản | ghi build terminal từ `terminal_info()` |

Phiên bản thực tế ghi vào `docs/poc_v0_0_setup.md`. Không pin số phiên bản chưa được cài thử.

## 4. Tài khoản, secret, dữ liệu

- `configs/accounts.example.yaml` (có trong repo, không chứa secret): `account_ref`, `mode` (SANDBOX/DEMO/LIVE), `expected_login`, `expected_server`, `terminal_path`, `secret_ref`, `execution_enabled`.
  - Schema chặn ngay từ lúc nạp cấu hình: LIVE luôn `execution_enabled=false` trong v0.0, SANDBOX không có worker broker.
- Thông tin đăng nhập: `accounts/*.json` (đã trong `.gitignore`, quyền 600). Log đi qua bộ lọc che (redact) password/token.
  - `demo.json`: 3 tài khoản XM Demo. **Mọi test POC chỉ chạy trên Demo 1** (phần tử đầu).
  - `sandbox.json`: 1 tài khoản XM Demo dành cho nghiên cứu, áp mọi quy tắc Demo; không dùng cho test POC.
  - `live.json`: không đọc, không mở khi Host chưa cho phép; code chặn và có test.
- Dữ liệu: `~/moonie-data/` trên SSD, ngoài repo.
  - `raw/bars/broker=XM/symbol=<exact>/tf=<TF>/date=YYYY-MM-DD.parquet`
  - `raw/ticks/...`, `snapshots/symbol_info/*.json`, `state/gateway.sqlite`, `logs/`
  - Mỗi bản ghi có `open_time_utc`, `close_time_utc`, `ingest_at`, `available_at` (null nếu là dữ liệu tải bù lịch sử), `source`.
- Quota/retention cấu hình được: dừng ghi tick mới và báo khi vượt quota.
- `.gitignore` hiện có lẫn dòng lệnh PowerShell ở dòng đầu/cuối. Sẽ sửa và thêm `configs/accounts.yaml`, `*.env`, `moonie-data/`.

## 5. Risk cap cho lệnh thử Demo — CẦN HOST QUYẾT

Ước tính, chưa xác minh: XM GOLD contract 100 oz, min lot 0.01. Lot 0.01 với SL cách 5 USD thì rủi ro ≈ 5 USD, tức **5% của tài khoản 100 USD**, vượt xa mức 0.5% hoặc 1%. Với 1% (1 USD), SL chỉ được cách khoảng 1 USD giá vàng, không hợp lý với M15.
→ Nếu tuân thủ nguyên tắc, Risk Engine sẽ chặn (BLOCKED, `VOLUME_BELOW_MIN`) hầu hết lệnh GOLD market. Kết quả này hợp lệ, nhưng khi đó không chứng minh được vòng đời lệnh market.

Phương án đề xuất (Host chọn):
- **A (khuyến nghị):** Tách hai loại test.
  - Test vòng đời bằng lệnh pending GOLD đặt xa giá (không khớp) để kiểm tra đặt/sửa/hủy, và bằng lệnh market 0.01 lot với "POC lifecycle cap": rủi ro tối đa X USD/lệnh, tối đa N lệnh, đóng ngay sau khi xác minh.
  - Profile này được dán nhãn `POC_LIFECYCLE`, không phải profile giao dịch, chỉ dùng trên Demo.
  - Test risk sizing chạy riêng với profile 0.5%/1%, kỳ vọng ra BLOCKED.
- **B:** Chỉ test lệnh pending cộng sizing (không mở market). Vòng đời market/close/partial fill để `UNVERIFIED`.
- **C:** Dùng Demo có số dư lớn hơn cho test vòng đời; tài khoản 100 USD dùng cho test sizing.

## 6. Ma trận test (rút gọn; trạng thái báo cáo PASS/FAIL/UNVERIFIED)

| ID | Test | Loại |
|---|---|---|
| T01 | Sai login/server so với cấu hình → mọi command bị chặn, 0 request ra MT5 | unit + Demo |
| T02 | Mode LIVE / SANDBOX gửi lệnh → bị chặn từ lớp cấu hình và gateway | unit |
| T03 | Quote stale → chặn mở/tăng rủi ro; hủy pending vẫn được gửi | unit + Demo |
| T04 | Volume < min lot / margin thiếu / stop distance vi phạm / net R:R < 1.5 → reason code | unit + Demo |
| T05 | Hai request đồng thời cùng idempotency key → tối đa 1 broker order | unit + Demo |
| T06 | Kill gateway sau khi worker gửi nhưng trước khi lưu kết quả → restart, reconcile, gửi lại cùng key → không trùng | fixture + Demo |
| T07 | Worker timeout → UNKNOWN → chặn tới khi reconcile | unit + Demo |
| T08 | Stop: chặn market/pending mới/sửa tăng rủi ro; cho phép hủy; giữ SL vị thế; không đụng lệnh Host | unit + Demo |
| T09 | Restart khi stop bật → vẫn khóa, bộ đếm risk giữ nguyên | unit + Demo |
| T10 | Mất mạng / kill terminal MT5 → health báo, không có lệnh mới, kết nối lại và reconcile | Demo |
| T11 | Symbol mapping GOLD, snapshot hợp đồng, phiên giao dịch | Demo |
| T12 | Coverage H4/M15 và tick: khoảng lấy được, giới hạn mỗi truy vấn, lỗ hổng, trùng | Demo |
| T13 | Replay đọc lại Parquet khớp nguồn (OHLC, thời gian, volume) | Demo |
| T14 | Latency p50/p95/p99 theo chặng: broker → worker → Linux, gateway round-trip, order round-trip; so sánh Linux hỏi HTTP với worker đẩy | Demo |
| T15 | Tài nguyên: CPU/RAM của 1 terminal MT5 + worker (gồm vòng đọc tick) + gateway; thử terminal thứ 2 chỉ để đo tài nguyên, không gửi lệnh | Demo |
| T17 | Cấu hình trỏ tới `live.json` → worker không mở file, từ chối khởi động | unit |
| T16 | Soak 72h (PROPOSED), có khoảng thị trường mở | Demo |

Ngưỡng ban đầu (PROPOSED, chốt sau benchmark đầu tiên và trước vòng nghiệm thu):
- Quote stale: > 10 s khi phiên đang mở.
- Worker timeout: 10 s.
- Phục hồi sau restart: < 60 s.
- RAM toàn bộ POC: < 3 GiB.

## 7. Thứ tự thực hiện

1. **Host:** duyệt plan, quyết các mục ở mục 9, chạy các lệnh cần sudo (cài Wine), tạo XM Demo và lưu secret.
2. Viết khung code + test thuần Linux: config, gateway, FakeWorker, intent store, CLI. Phần này làm được ngay sau khi plan được duyệt, không cần MT5.
3. Cài MT5 + Windows Python trong Wine, viết mt5_worker, chạy T01, T11, T12 (chỉ đọc).
4. Chạy test lệnh Demo (T03–T10) theo risk cap Host chọn.
5. Benchmark, soak, viết `poc_v0_0_setup.md`, `poc_v0_0_report.md`, `symbol_mapping.json`, `replay_v0_1_proposal.md`.
6. Nếu Wine không đạt: báo cáo FAIL kèm bằng chứng, đề xuất thử trên Windows host/VM (cần Host đồng ý).

## 8. Sai khác so với thiết kế
- Gateway tách thành 2 process (Linux service + Wine worker). Vẫn là một thành phần "gateway" về quyền hạn; không thay đổi quyền.
- Docker hoãn tới v0.1.
- Python Linux 3.12 qua `uv` thay cho 3.10 hệ thống (3.10 đã EOL).
- Thêm kênh đẩy giá worker → Linux và worker tự đăng nhập từ `accounts/` (proposal `mt5_connection_linux.md`).

## 9. Quyết định cần Host
1. Duyệt kiến trúc mục 2.
2. Risk cap lệnh thử Demo: A / B / C (mục 5); nếu chọn A thì giá trị X USD/lệnh và N lệnh.
3. Cho phép cài `uv` + Python 3.12 cho môi trường dev.
4. Host tự chạy lệnh cài Wine cần sudo (agent cung cấp script) và tự nhập thông tin XM Demo vào file secret. Agent không nhận mật khẩu qua chat.
