# Moonie v0.0 — Phương án POC (trước khi viết code)

Trạng thái: **APPROVED (Host duyệt kiến trúc §2, 2026-12-24).** Còn chờ: risk cap §5 (sau bước đo margin). Chưa có code, chưa có kết quả đo MT5.
Cập nhật 2026-12-24 theo `docs/proposal/poc_v0_0_review_fixes.md` (APPROVED).
Tham chiếu: `docs/v0.0.txt` (brief), `docs/idea_v2.txt`, `docs/AGENTS.md` (quy ước REQUIRED/PROPOSED/TBD/POC).

## 0. Hiện trạng máy đích (đo ngày 2026-12-11, cập nhật 2026-12-24)

| Mục | Giá trị | Ghi chú |
|---|---|---|
| OS | Ubuntu 22.04.5 LTS | khớp REQUIRED |
| CPU / RAM | 12 luồng / 15 GiB (≈10 GiB khả dụng lúc đo) | |
| Disk `/` | 168 GB, trống 147 GB | HDD ngoài: chưa kiểm tra |
| Python hệ thống | 3.10.12, không dùng (EOL 10/2026) | |
| Python dự án | 3.12.16 qua `uv` 0.13.14 trong `.venv`; toàn bộ `requirements.txt` đã cài và import thử | `requirements.lock` (2026-12-24) |
| Docker | 29.10.2 | v0.0 chỉ dùng cho đo thử T20, xem §2.4 |
| Wine / MT5 | winehq-staging 12.0~rc3 + Windows Python 3.12.10 + `MetaTrader5` 5.0.6231; terminal XM build 6416 portable tại `C:\MT5\demo1` | xem `poc_v0_0_setup.md` |

## 1. Mục tiêu POC

Chứng minh bằng đo đạc: (a) MT5 chạy ổn trên Ubuntu qua Wine, (b) lấy được dữ liệu và metadata GOLD từ XM Demo, (c) vòng đời lệnh Demo an toàn: đúng tài khoản, không gửi trùng, phục hồi sau lỗi, stop hoạt động. Không làm chiến lược, Web UI, AI hoặc Live execution.

## 2. Kiến trúc đề xuất

```
 Linux native (Python 3.12 venv)                     Wine prefix riêng (Windows Python + MT5)
┌──────────────────────────────────────────┐        ┌──────────────────────────────────┐
│ moonie CLI ──HTTP+token──▶ Gateway service│──HTTP──▶ mt5_worker (adapter mỏng)        │
│                           - account/mode  │ 127.0.0.1  - một luồng gọi MetaTrader5    │
│                           - intent store  │ + token    - kiểm tra login trước mỗi lệnh│
│                             (SQLite WAL)  │        │     ghi                          │
│                           - idempotency   │        │   - kiểm tra giá ngay lúc gửi    │
│                           - stop lock     │        │        │                         │
│                           - pre-checks    │        │        ▼                         │
│                           - reconcile     │        │   terminal64.exe (XM Demo,       │
│ collector ──▶ raw Parquet + snapshot JSON │        │   portable)                      │
└──────────────────────────────────────────┘        └──────────────────────────────────┘
```

### 2.1 Vì sao tách Gateway (Linux) và mt5_worker (Wine)
- Gói `MetaTrader5` chỉ chạy trên Windows Python. Toàn bộ logic an toàn đặt ở **Gateway trên Linux**: định danh tài khoản, quyền theo mode, idempotency, stop, pre-check, reconcile. Phần này test được bằng pytest với `FakeWorker`, không phụ thuộc Wine.
- `mt5_worker` chỉ dịch request JSON sang lệnh gọi MT5 và **không tự quyết định**. Lớp phòng thủ thứ hai: trước mỗi lệnh ghi, worker so sánh `account_info().login/server` với giá trị được cấu hình lúc khởi động và từ chối nếu lệch.
- Worker chỉ dùng thư viện chuẩn (`http.server`) cộng `MetaTrader5`/`numpy`. Môi trường Windows Python ít gói, ít chỗ hỏng.
- Phương án dự phòng (Windows host/VM hoặc EA MQL5) chỉ cần thay worker, giữ nguyên Gateway và test.
- "Chỉ gateway gửi lệnh" vẫn đúng: worker là một phần nội bộ của gateway, chỉ nghe `127.0.0.1` và chỉ nhận request có token của Gateway.

### 2.1b Kết nối MT5 và lấy giá
Theo `docs/proposal/mt5_connection_linux.md` (APPROVED 2026-12-11, sửa 2026-12-24):
- Worker tự đăng nhập (`initialize(path, login, password, server, timeout)`), kiểm tra login/server, giữ một phiên suốt vòng đời, tự kết nối lại có giới hạn.
- **v0.0 lấy giá bằng HTTP sẵn có** (Linux hỏi worker). Đo độ trễ và CPU trong T14/T15.
- Kênh đẩy giá worker → Linux **hoãn** (Host, 2026-12-24). Chỉ làm khi số đo T14 không đạt ngưỡng Host chốt. Thiết kế giữ sẵn: `GET /stream` trên cổng HTTP của worker, từng dòng JSON, dùng chung token, mỗi message có `seq`, heartbeat 1 s, hàng đợi có giới hạn, tràn thì gửi `gap`.

### 2.2 Interface Gateway (theo brief mục 3)
`health`, `account_identity`, `symbol_info(symbol)`, `bars(symbol, tf, from, to)`, `ticks(symbol, from, to)`, `submit(intent)`, `modify_pending`, `cancel_pending`, `close_position`, `reconcile()`, `stop(on/off)`.
Mọi lệnh ghi đều kèm `account_ref`, `mode` và `idempotency_key`.

### 2.3 Intent, chống gửi trùng, quyền sở hữu
- Trạng thái intent: `NEW → SUBMITTING → ACCEPTED | REJECTED | UNKNOWN → RECONCILED`. Ghi vào SQLite (WAL, transaction) **trước** khi gửi sang worker (write-ahead).
- `idempotency_key` là UNIQUE: request thứ hai cùng key nhận lại kết quả/trạng thái của intent cũ, không gửi lần hai.
- Timeout → `UNKNOWN` → chặn gửi mọi lệnh mở mới đến khi `reconcile()` xác định được kết quả.
  - Reconcile không tìm thấy lệnh → intent vẫn `UNKNOWN` (`RECONCILE_NOT_FOUND`), vẫn chặn (brief 4.4). Host kiểm tra terminal rồi chạy `moonie resolve <account> <intent_id>`; Gateway reconcile thêm một lần, nếu vẫn không thấy mới đóng intent (`HOST_CONFIRMED_NOT_FOUND`).
- Khởi động lại: lock mặc định bật, đối soát orders/deals/positions xong mới mở quyền. Stop và bộ đếm risk được giữ qua restart, không tự mở khóa.

**Một vị thế mỗi symbol/account** (idea_v2 §11):
- Mỗi account chỉ có **một vị thế hoặc lệnh pending của bot cho mỗi symbol**.
- Pre-check: đã có lệnh/vị thế của bot trên symbol đó (tính cả intent `SUBMITTING`/`UNKNOWN`) → chặn, `DUPLICATE_EXPOSURE`.
- Trước khi gửi lệnh: gọi `order_check` (idea_v2 §11).

**Bộ đếm risk theo profile** (brief 4.5; `miledas_comparison.md` C1, Host duyệt 2026-12-24):
- Profile Demo 1% (idea_v2 §11): lỗ ngày 3%, lỗ tuần 6%, tổng rủi ro mở 3%, tối đa 3 vị thế.
- Vượt → chặn lệnh mở mới: `DAILY_LOSS_LIMIT`, `WEEKLY_LOSS_LIMIT`, `OPEN_RISK_LIMIT`, `MAX_POSITIONS`. Không tự đóng vị thế.
- Lỗ ngày/tuần = (equity đầu kỳ − equity hiện tại) / equity đầu kỳ. Equity đầu kỳ ghi vào SQLite lần đầu thấy kỳ mới (ngày UTC, tuần bắt đầu thứ Hai UTC), giữ qua restart.
- Rủi ro mở = tổng lỗ dự kiến tại SL của lệnh bot còn hoạt động + lệnh mới. Lệnh Host chỉ được đếm vào số vị thế; lỗ dự kiến của lệnh Host `TBD` (chưa tính ở v0.0).

**Trần lot cứng** (`miledas_comparison.md` C2): `max_lot_per_order` của từng tài khoản, v0.0 tối đa **0.01**. Vượt → `LOT_ABOVE_CAP`. Kiểm tra ở Gateway và ở worker.

**Khi bật stop** (REQUIRED, AGENTS.md "Permissions and Trading Constraints"): Gateway tự gửi lệnh hủy cho mọi pending của bot; giữ nguyên vị thế và SL đã đặt; không đụng lệnh Host.

**`magic` và `comment`:**
- `magic`: mỗi `account_ref` một giá trị cố định, khác 0, khai báo trong `accounts.yaml`; schema kiểm tra duy nhất. Lệnh Host tự đặt có magic = 0.
- `comment`: `mn:` + 12 ký tự đầu của `intent_id` (ULID), tổng ≤ 16 ký tự. Bảng ánh xạ đầy đủ lưu trong SQLite.
- **TBD/POC (T11b):** XM có giữ nguyên `comment` không. Nếu không giữ, đối soát theo `magic` + symbol; quy tắc một lệnh mỗi symbol bảo đảm khớp đúng.

**Quyền sở hữu lệnh** (idea_v2 §18):
- Ticket thuộc bot khi và chỉ khi `magic` đúng của account **và** có intent tương ứng trong SQLite. Ngược lại → chặn, `NOT_OWNER`, 0 request ra MT5. Lệnh của Host chỉ được đọc để tính exposure.
- Lớp thứ hai ở worker: trước khi sửa/hủy/đóng, đọc lại ticket và so `magic` với request.

**Giới hạn sửa lệnh** (Host chốt 2026-12-24):
- Tối đa **3 lần sửa** (SL/TP/giá pending) mỗi ticket trong cả vòng đời, hai lần sửa cách nhau **≥ 60 s**. Vượt → chặn, `MODIFY_LIMIT`, 0 request ra MT5.
- Ngưỡng trong config, schema kiểm tra. Bộ đếm lưu SQLite, giữ qua restart.
- Hủy và đóng không bị giới hạn.

### 2.4 Docker
- v0.0: Gateway, worker và CLI chạy **native** (systemd user service ở bước soak test). Ít biến số nhất để chứng minh Wine.
- T20 (chỉ đo, không gửi lệnh): chạy worker + terminal Demo 1 trong một container, so với native.
- Từ v0.1: mỗi tài khoản một container (wine + xvfb + worker), Gateway riêng, container training ở mạng riêng không tới Gateway — **chỉ khi** số đo T20 không kém native; nếu kém thì giữ native. Gateway bind `127.0.0.1`/IP bridge Docker, có token và firewall.
- Chia tài nguyên (`TBD/POC`, chốt theo T15/T20): ưu tiên CPU cho execution; training lấy phần còn lại và bị tạm dừng trước khi ảnh hưởng execution (idea_v2 §9).

### 2.5 Worker: một luồng MT5 và kiểm tra giá lúc gửi
- Trong mỗi worker chỉ **một luồng** gọi `MetaTrader5`. Việc khác xếp hàng; **lệnh ghi ưu tiên** trước việc đọc. Hàng đợi có giới hạn; đầy → `WORKER_BUSY`. Đọc lịch sử dài được chia nhỏ.
- Các tài khoản vẫn chạy song song (mỗi tài khoản một terminal + worker). Training ở process riêng, không qua MT5.
- **Trần lot lần hai:** worker từ chối `LOT_ABOVE_CAP` nếu `volume` vượt `max_lot` trong request.
- **Kiểm tra giá liền một mạch** (brief 4.4): Gateway gửi kèm `max_quote_age_ms`, `max_spread_points`, `deviation`. Worker trong cùng một bước: kiểm tra login/server → `symbol_info_tick` → vượt ngưỡng thì từ chối (`QUOTE_STALE`, `SPREAD_TOO_WIDE`) → không thì `order_send` với đúng giá vừa đọc.
  - Tuổi giá tính bằng giờ UTC đã chuyển đổi (§2.6).
  - Phân biệt "thị trường đóng cửa" (theo phiên trong snapshot) với "giá cũ".
  - Lệnh hủy pending bỏ qua kiểm tra này.
- **AlgoTrading:** mỗi lần khởi động, worker kiểm tra `terminal_info().trade_allowed` và `account_info().trade_expert`. False → chỉ đọc, `TERMINAL_TRADE_DISABLED`, health báo rõ.
- **Build terminal:** ghi `terminal_info().build` mỗi lần khởi động. Build đổi → chỉ đọc, đến khi Host xác nhận sau smoke test T01 và T11.

### 2.6 Giờ server → UTC
- Giờ server XM (giả định GMT+2 mùa đông, GMT+3 mùa hè, đổi theo lịch Mỹ) = **giờ New York + 7 giờ**. Chuyển đổi: `(server_naive − 7h)` gán múi `America/New_York` → đổi sang UTC. Không duy trì bảng ngày đổi giờ.
- **TBD/POC:** XM có dùng đúng quy ước này. Kiểm chứng: mỗi lần worker khởi động/kết nối lại khi thị trường mở, so `tick.time_msc` mới nhất với giờ UTC máy, làm tròn giờ chẵn → offset đo được. Lệch với công thức → dừng ghi dữ liệu, `TIME_OFFSET_MISMATCH`.
- Lưu cả `server_time` gốc và `time_utc`.
- Health kiểm tra `timedatectl` báo đồng bộ NTP; không đồng bộ → `CLOCK_UNSYNCED`, chặn lệnh mới.
- Giờ đổi DST rơi vào sáng Chủ nhật giờ New York, lúc GOLD đóng cửa → không có giờ nhập nhằng.
- **Hiển thị cho Host** (log đọc, báo cáo, UI sau này): đổi UTC sang giờ Việt Nam (`Asia/Ho_Chi_Minh`, UTC+7, không DST). Dữ liệu vẫn lưu UTC.

## 3. Phiên bản và cài đặt

| Thành phần | Trạng thái | Cách chốt |
|---|---|---|
| Python Linux | **Đã cài** 3.12.16 qua `uv` vào `.venv` | `requirements.lock` |
| Gói Linux | **Đã cài** toàn bộ `requirements.txt`, import thử đạt (2026-12-24) | `requirements.lock` |
| Wine | **Đã cài**; hiện là winehq-staging 12.0~rc3 (Host giữ, 2026-12-24) | ghi `wine --version` |
| Windows Python trong Wine | **Đã cài** 3.12.10 amd64 + `MetaTrader5` 5.0.6231 | ghi `pip freeze` của prefix |
| MT5 terminal | **Đã có** build 6416, portable tại `C:\MT5\demo1` trong `~/.wine-moonie-xmdemo`. AlgoTrading: **chưa bật** | ghi build từ `terminal_info()` |
| Chạy không màn hình | `TBD`: cần quyết trước soak test T16 và T10 (Xvfb native hoặc image Docker nếu T20 đạt) | |

Phiên bản thực tế ghi vào `docs/poc_v0_0_setup.md`. Không pin số phiên bản chưa được cài thử.

## 4. Tài khoản, secret, dữ liệu

- `configs/accounts.example.yaml` (có trong repo, không chứa secret): `account_ref`, `mode` (SANDBOX/DEMO/LIVE), `expected_login`, `expected_server`, `terminal_path`, `secret_ref`, `execution_enabled`, `magic`, `max_lot_per_order`, `risk_profile`.
  - Schema chặn ngay từ lúc nạp cấu hình: LIVE luôn `execution_enabled=false` trong v0.0, SANDBOX không có worker broker, chỉ Demo 1 (`accounts/demo.json#0`) được `execution_enabled=true`, `magic` khác 0 và duy nhất, `max_lot_per_order` ≤ 0.01.
- Thông tin đăng nhập: `accounts/*.json` (trong `.gitignore`, quyền `600`). Log đi qua bộ lọc che (redact) password/token.
  - `demo.json`: 3 tài khoản XM Demo. **Mọi test lệnh POC chỉ chạy trên Demo 1** (phần tử đầu).
  - Demo 2: chỉ đăng nhập **chỉ đọc** để test cô lập (T15, B11), không gửi lệnh.
  - `sandbox.json`: 1 tài khoản XM Demo dành cho nghiên cứu, áp mọi quy tắc Demo; không dùng cho test POC.
  - `live.json`: không đọc, không mở khi Host chưa cho phép; code chặn và có test.
- Dữ liệu: `~/moonie-data/` trên SSD, ngoài repo.
  - `raw/bars/broker=XM/symbol=<exact>/tf=<TF>/date=YYYY-MM-DD.parquet`
  - `raw/ticks/...`, `snapshots/symbol_info/*.json`, `state/gateway.sqlite`, `logs/`
  - Mỗi bản ghi có `server_time`, `open_time_utc`, `close_time_utc`, `ingest_at`, `available_at` (null nếu là dữ liệu tải bù lịch sử), `source`.
- Quota/retention cấu hình được: dừng ghi tick mới và báo khi vượt quota.
- `.gitignore` đã có `accounts/`, `.env`, `*.env`, `configs/accounts.yaml`, `moonie-data/`.

## 5. Risk cap cho lệnh thử Demo — CẦN HOST QUYẾT (sau bước đo margin)

**Bước đo margin (chỉ đọc, trong T11), làm trước khi Host chọn:** `symbol_info` GOLD, `order_calc_margin` cho 0.01 lot mua/bán, `order_calc_profit` cho vài khoảng SL, `order_check` cho một lệnh mẫu. Ghi số thật vào bảng dưới.

Đo trên XM Demo 1 ngày 2026-12-24 03:02 UTC (`moonie probe demo1 GOLD`, build 6416; file `~/moonie-data/snapshots/symbol_info/20261224T030240Z_demo1_GOLD.json`):

| Số đo | Giá trị |
|---|---|
| Số dư Demo 1 | 100 USD, leverage 1:100 |
| Contract size, min lot, lot step | 100 oz; 0.01; **0.001** (max 50) |
| Margin 0.01 lot mua / bán (giá ≈ 3633) | 36.34 / 36.33 USD (≈ 36 % tài khoản) |
| Lỗ 0.01 lot khi SL cách 1 / 5 / 10 USD | 1 / 5 / 10 USD (= 1 / 5 / 10 % tài khoản) |
| Spread lúc đo | 51 points (0.51 USD), thả nổi |
| Khớp lệnh | Market execution, chỉ IOC; stops/freeze level 0 |
| `order_check` lệnh mẫu (03:46 UTC) | BUY market 0.01, SL 5 USD: retcode 0, margin 36.33, margin level 275 %; BUY LIMIT xa giá: retcode 0, margin 0; 0.02 lot → worker chặn `LOT_ABOVE_CAP`. Chạy được khi AlgoTrading tắt (chỉ kiểm tra, không gửi) |

Hệ quả: với profile 1 %, ngân sách rủi ro mỗi lệnh là 1 USD → SL phải ≤ 1 USD giá vàng (≈ 2 lần spread). Gần như mọi lệnh GOLD market sẽ bị chặn `VOLUME_BELOW_MIN`.

Ước tính trước khi đo (giữ để đối chiếu):
- Lot 0.01 với SL cách 5 USD → rủi ro ≈ 5 USD, tức **5% của tài khoản 100 USD**, vượt xa 0.5% hoặc 1%. Với 1% (1 USD), SL chỉ được cách khoảng 1 USD giá vàng, không hợp lý với M15.
- Margin 0.01 lot (giả định giá 4.000, leverage 1:100) ≈ 40 USD, tức 40% tài khoản → chỉ đủ khoảng 1 vị thế mỗi lúc.

→ Nếu tuân thủ nguyên tắc, Risk Engine sẽ chặn (BLOCKED, `VOLUME_BELOW_MIN`) hầu hết lệnh GOLD market. Kết quả này hợp lệ, nhưng khi đó không chứng minh được vòng đời lệnh market.

Phương án (Host chọn sau bước đo):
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
| T02 | Mode LIVE / SANDBOX / Demo 2 gửi lệnh → bị chặn từ lớp cấu hình và gateway | unit |
| T03 | Quote stale / spread rộng (kiểm tra trong worker ngay lúc gửi) → chặn mở/tăng rủi ro; hủy pending vẫn được gửi | unit + Demo |
| T04 | Volume < min lot / vượt trần lot / margin thiếu / stop distance vi phạm / net R:R < 1.5 / vượt trần lỗ ngày, tuần, rủi ro mở, số vị thế → reason code | unit + Demo |
| T05 | Hai request đồng thời cùng idempotency key → tối đa 1 broker order (dùng pending xa giá) | unit + Demo |
| T06 | Kill gateway sau khi worker gửi nhưng trước khi lưu kết quả → restart, reconcile, gửi lại cùng key → không trùng (dùng pending xa giá) | fixture + Demo |
| T07 | Worker timeout → UNKNOWN → chặn tới khi reconcile (dùng pending xa giá) | unit + Demo |
| T08 | Stop: chặn market/pending mới/sửa tăng rủi ro; cho phép hủy; giữ SL vị thế; không đụng lệnh Host | unit + Demo |
| T09 | Restart khi stop bật → vẫn khóa, bộ đếm risk và bộ đếm sửa lệnh giữ nguyên | unit + Demo |
| T10 | Mất mạng / kill terminal MT5 → health báo, không có lệnh mới, kết nối lại và reconcile | Demo |
| T11 | Symbol mapping GOLD, snapshot hợp đồng, phiên giao dịch; đo margin/profit/`order_check` chỉ đọc (§5); offset giờ server (§2.6) | Demo |
| T11b | Pending xa giá có `comment`: đọc lại qua `orders_get`/`history_orders_get` trước và sau khi hủy → ghi XM giữ hay đổi comment | Demo |
| T12 | Coverage H4/M15 và tick: khoảng lấy được, giới hạn mỗi truy vấn, lỗ hổng, trùng | Demo |
| T13 | Replay đọc lại Parquet khớp nguồn (OHLC, thời gian, volume) | Demo |
| T14 | Latency p50/p95/p99 theo chặng: broker → worker → Linux (hỏi HTTP), gateway round-trip, order round-trip, chi phí thêm của `symbol_info_tick` trước `order_send` | Demo |
| T15 | Tài nguyên: CPU/RAM của 1 terminal + worker + gateway; Demo 2 chỉ đọc: (1) worker Demo 1 trỏ vào terminal Demo 2 → `ACCOUNT_MISMATCH`; (2) hai worker chạy cùng lúc, gửi lệnh test qua Demo 1 → snapshot orders/positions Demo 2 không đổi | Demo |
| T16 | Soak theo phiên (#23, thay soak 72 h): 3 phiên 19:00–23:00 giờ Việt Nam. Mỗi phiên bật → đối soát, offset OK → 1 pending xa giá → theo dõi mỗi phút → `session-end` phải `FLAT` → tắt. Đạt: sẵn sàng < 120 s, phục hồi < 60 s, tick không cũ > 10 s quá 3 phút liền, RAM < 3 GiB, lệnh Host không đổi | Demo |
| T17 | Cấu hình trỏ tới `live.json` → worker không mở file, từ chối khởi động | unit |
| T18 | Quyền sở hữu: Host tự đặt pending xa giá; bot thử sửa/hủy/đóng → `NOT_OWNER`, lệnh Host không đổi. Giới hạn sửa: lần sửa thứ 4, hoặc sửa lần 2 trong 60 s → `MODIFY_LIMIT`; hủy/đóng vẫn gửi được | unit + Demo 1 |
| T19 | Đã có một pending của bot trên GOLD → yêu cầu mở lệnh thứ hai bị chặn `DUPLICATE_EXPOSURE`, 0 request ra MT5 | unit + Demo |
| T20 | Worker + terminal Demo 1 trong container: so CPU/RAM, độ trễ, kết nối lại với native. Chỉ đo, không gửi lệnh | Demo |

Unit test bổ sung (không cần MT5):
- Một luồng MT5: `mt5` giả, assert mọi lời gọi cùng thread id; stress HTTP song song; lệnh ghi không bị chặn sau việc đọc.
- Giờ: chuyển đổi server → UTC cho ngày mùa đông, mùa hè, tuần đổi giờ; hiển thị UTC → giờ Việt Nam.
- AlgoTrading tắt → health `TERMINAL_TRADE_DISABLED`, không gửi được lệnh.

Ngưỡng ban đầu (PROPOSED, chốt sau benchmark đầu tiên và trước vòng nghiệm thu):
- Quote stale: > 10 s khi phiên đang mở.
- Worker timeout: 10 s.
- Phục hồi sau restart: < 60 s.
- RAM toàn bộ POC: < 3 GiB.
- Sửa lệnh: 3 lần/ticket, cách nhau ≥ 60 s (Host chốt 2026-12-24).

## 7. Thứ tự thực hiện

1. **Host:** tạo XM Demo và lưu secret (kiến trúc §2 đã duyệt 2026-12-24).
2. **Xong 2026-12-24** (xem 7.1). Viết khung code + test thuần Linux: config, gateway, FakeWorker, intent store, CLI, chuyển giờ, giới hạn sửa lệnh, quyền sở hữu, bộ đếm risk, trần lot. Thêm CI GitHub Actions chạy `ruff` + `mypy` + `pytest` (không secret, không MT5). Làm được ngay, không cần MT5.
3. Cài MT5 terminal (portable) trong Wine, Host bật AlgoTrading, viết mt5_worker, chạy T01, T11 (gồm đo margin), T12 (chỉ đọc).
4. **Host** chọn A/B/C ở §5 theo số đo.
5. Chạy test lệnh Demo (T03–T10, T11b, T18, T19) theo risk cap Host chọn.
6. Benchmark (T14, T15), T20, soak (T16), viết `poc_v0_0_setup.md`, `poc_v0_0_report.md`, `symbol_mapping.json`, `replay_v0_1_proposal.md`.
7. Nếu Wine không đạt: báo cáo FAIL kèm bằng chứng, đề xuất thử trên Windows host/VM (cần Host đồng ý).

### 7.1 Kết quả bước 2 (2026-12-24)
- Code: `src/moonie/` (config, gateway, store, risk, timeconv, worker_api, worker_rules, service, cli). Mẫu cấu hình: `configs/accounts.example.yaml`.
- Test: 90 unit test trong `tests/`, chạy với `FakeWorker` → **kết quả fixture, chưa phải bằng chứng broker**. Phủ phần unit của T01–T09, T17, T18, T19, B1, B5, B7, B11, C1, C2.
- Đã thử cố ý làm hỏng 6 kiểm tra an toàn (giới hạn sửa, magic, stop, timeout → UNKNOWN, định danh tài khoản, chặn khi UNKNOWN): mỗi lần đều có test báo lỗi.
- CI: `.github/workflows/test.yml` (ruff + mypy + pytest), đã chạy thử trong môi trường sạch giống CI: đạt.
- Chi tiết chốt khi viết code:
  - Lần chạy đầu với một terminal: build chưa được xác nhận → chỉ đọc cho tới khi Host chạy `moonie build-confirm` (sau T01, T11).
  - `worker_rules.py` chỉ dùng thư viện chuẩn; worker trong Wine dùng lại nguyên file. Gateway gửi kèm offset giờ server, nên worker không cần dữ liệu múi giờ.
  - Lệnh sửa làm tăng rủi ro phải qua lại kiểm tra rủi ro mỗi lệnh và rủi ro mở.
- Còn `TBD` cho bước 3: phân biệt "thị trường đóng cửa" với "giá cũ" (cần lịch phiên từ T11); client HTTP tới worker; worker thật.

### 7.2 Tiến độ bước 3 (2026-12-24)
- Đã có: `mt5_worker` (Windows Python, một luồng MT5, hàng đợi ưu tiên ghi, tự đăng nhập, kiểm tra định danh khi khởi động), client `http_worker`, lệnh `moonie worker run`, `moonie gateway serve`, `moonie probe`. 13 test worker với `MetaTrader5` giả, gồm luồng HTTP thật Gateway → worker.
- **T01 (Demo, đo thật): PASS.** Worker trỏ vào terminal Demo 1 nhưng cấu hình login sai → từ chối khởi động `ACCOUNT_MISMATCH` sau 0.6 s, không mở cổng HTTP.
- **T11 (Demo, đo thật):** symbol `GOLD`, snapshot hợp đồng, margin, lỗ theo SL (§5), offset giờ đo được +2 h = công thức NY+7 (B1). `docs/symbol_mapping.json` đã ghi. Còn thiếu: lịch phiên, `order_check` mẫu.
- **T12 (Demo, đo thật, chỉ đọc):**
  - M15: ~100 000 nến, sớm nhất 2022-09-29 (khớp giới hạn "Max bars" 100 000 của terminal: `TBD/POC` có phải giới hạn của XM không). Truy vấn 1 năm (~23 500 nến) chạy tốt; ~70 000 nến → `Invalid params` → collector phải chia nhỏ.
  - Khoảng không có dữ liệu vẫn trả về 1 nến nằm **ngoài** khoảng hỏi → collector phải lọc lại theo thời gian.
  - H4: 24 143 nến từ 2001-06-03.
  - Tick: ~15 000/giờ, ~290 000/ngày, 1,49 triệu/tuần; truy vấn 7 ngày mất 19,6 s.
- Đã làm thêm (2026-12-24, chi tiết và đường dẫn bằng chứng trong `docs/poc_v0_0_report.md`):
  - `order_check` mẫu (§5), lịch phiên GOLD (nghỉ 00:00–01:00 giờ server mỗi ngày).
  - Collector Parquet + coverage (T12): M15 100 000 nến, H4 24 142 nến (H4 thật từ 2013-05-09; trước đó là nến ngày), tick 4 ngày.
  - T13 replay: 0 sai lệch. T14 đọc: worker p50 15 ms, Gateway p50 75 ms. T15: 2 terminal + 2 worker + Gateway ≈ 1,2 GiB.
  - Demo 2 chỉ đọc trong `C:\MT5\demo2`, cùng prefix Moonie.
- Chưa làm (lúc đó): T11b và vòng đời lệnh (chờ AlgoTrading trong terminal Moonie + risk cap §5), T10, T16, T20.

### 7.2b Bước 4–6 (2026-12-24)
- Host chọn risk cap A (#17) và bật AlgoTrading; agent chạy `scripts/demo_lifecycle.py` (18/18 PASS lần cuối) và `scripts/demo_t10.py` trên Demo 1. T03–T11b, T15, T18, T19 có bằng chứng Demo; chi tiết trong `docs/poc_v0_0_report.md` §1.
- 5 lỗi tìm ra khi chạy trên broker thật, đã sửa (report §7).
- T20 đo trong container (`docker/t20/`): không kém native.
- T16 soak 72 h chạy từ 2026-12-24 05:25 UTC trên Xvfb (Xvfb chạy trong container vì máy chưa cài gói `xvfb`). Dừng sau 2,0 h (0 lỗi) khi Host đổi sang soak theo phiên (#23). Đã thêm lệnh `session-end` và `scripts/session_soak.py`; runner chạy 3 phiên 24/12, 26/12, 29/12.

### 7.3 Đầu ra (2026-12-24)
- `docs/poc_v0_0_report.md`: kết quả từng test và bằng chứng. Gate v0.0 chờ soak theo phiên T16 (phiên cuối kết thúc 2026-12-29 23:00 giờ Việt Nam).
- `docs/replay_v0_1_proposal.md` (`PROPOSED`).
- `docs/symbol_mapping.json` có thêm lịch phiên và coverage.

## 8. Sai khác so với thiết kế
- Gateway tách thành 2 process (Linux service + Wine worker). Vẫn là một thành phần "gateway" về quyền hạn; không thay đổi quyền.
- Docker cho execution hoãn tới v0.1, tùy kết quả T20.
- Python Linux 3.12 qua `uv` thay cho 3.10 hệ thống (3.10 đã EOL).
- Worker tự đăng nhập từ `accounts/` (proposal `mt5_connection_linux.md`).
- Kênh đẩy giá worker → Linux hoãn; v0.0 hỏi giá qua HTTP.

## 9. Quyết định

### 9.1 Nhật ký quyết định
Mỗi khi Host quyết một việc, agent cập nhật dòng tương ứng. Không xóa dòng cũ; nếu quyết định thay đổi thì ghi dòng mới. Plan đổi trạng thái thành `APPROVED` khi Host duyệt kiến trúc §2.

| # | Câu hỏi | Quyết định | Ngày | Ảnh hưởng tới |
|---|---|---|---|---|
| 1 | Kênh đẩy giá worker → Linux trong v0.0? | Làm trong v0.0 | 2026-12-11 | §2.1b |
| 2 | Worker có giữ password? | Tự đăng nhập từ `demo.json`, `sandbox.json`; không động vào `live.json` | 2026-12-11 | §2.1b, §4 |
| 3 | Vai trò `sandbox.json`? | Tài khoản XM Demo nghiên cứu, áp quy tắc Demo; test POC chỉ trên Demo 1 | 2026-12-11 | §4 |
| 4 | Python Linux | 3.12 qua `uv`; đã cài, có `requirements.lock` | 2026-12-24 | §0, §3 |
| 5 | Kênh đẩy giá (thay #1) | **Hoãn**; v0.0 hỏi giá qua HTTP, chỉ làm khi T14 không đạt | 2026-12-24 | §2.1b, T14 |
| 6 | Giờ server | "New York + 7" kèm so offset đo được; hiển thị cho Host bằng giờ Việt Nam | 2026-12-24 | §2.6 |
| 7 | Một vị thế mỗi symbol/account | Đồng ý, `DUPLICATE_EXPOSURE` | 2026-12-24 | §2.3, T19 |
| 8 | Docker | v0.0 native; T20 chỉ đo; container từ v0.1 chỉ khi T20 không kém native | 2026-12-24 | §2.4, T20 |
| 9 | Kiểm tra giá lúc gửi | Liền một mạch trong worker | 2026-12-24 | §2.5, T03, T14 |
| 10 | AlgoTrading / build terminal | Host bật nút một lần; worker tự chuyển chỉ đọc khi tắt hoặc build đổi | 2026-12-24 | §2.5, §3 |
| 11 | `magic` / `comment` | Theo §2.3; kiểm chứng T11b | 2026-12-24 | §2.3, §4 |
| 12 | Quyền sở hữu lệnh | Đồng ý `NOT_OWNER`; giới hạn sửa 3 lần/ticket, cách ≥ 60 s | 2026-12-24 | §2.3, T18 |
| 13 | Demo 2 | Đăng nhập chỉ đọc để test cô lập, `execution_enabled=false` | 2026-12-24 | §4, T15 |
| 14 | Đo margin trước khi chọn risk cap | Đồng ý; bước chỉ đọc trong T11 | 2026-12-24 | §5, T11 |
| 15 | Chạy terminal không màn hình | Xvfb (màn hình ảo) cho T10, T16; cần cài gói `xvfb` | 2026-12-24 | §3, T10, T16 |
| 16 | Kiến trúc §2 | Duyệt; đã so với Miledas (`docs/proposal/miledas_comparison.md`) | 2026-12-24 | toàn plan |
| 17 | Risk cap A/B/C (và X USD, N lệnh nếu A) | **A**: X = 3 USD/lệnh, N = 5 lệnh market; profile `poc_lifecycle` (chỉ Demo 1), lỗ ngày 5 %, tuần 10 %, 1 vị thế; còn lại dùng pending xa giá. Test sizing chạy riêng với `demo_1pct` (kỳ vọng BLOCKED) | 2026-12-24 | §5, T03–T10, T18, T19 |
| 18 | Bộ đếm risk theo profile | Profile Demo 1%: lỗ ngày 3%, tuần 6%, rủi ro mở 3%, tối đa 3 vị thế | 2026-12-24 | §2.3, T04 |
| 19 | Trần lot | 0.01 cho Demo trong v0.0; kiểm tra ở Gateway và worker | 2026-12-24 | §2.3, §2.5, §4, T04 |
| 20 | CI | GitHub Actions: ruff + mypy + pytest | 2026-12-24 | §7 |
| 21 | Terminal cho Moonie | Copy terminal XM từ `~/.wine` sang `~/.wine-moonie-xmdemo` `C:\MT5\demo1`, portable; nếu không chạy thì dùng `~/.wine` | 2026-12-24 | §3 |
| 22 | Bản Wine | Giữ winehq-staging 12.0~rc3; ghi rõ trong báo cáo | 2026-12-24 | §0, §3 |
| 23 | Khung giờ giao dịch, T16 | Chỉ giao dịch 19:00–23:00 giờ Việt Nam, không giữ lệnh qua đêm. T16 đổi từ soak 72 h sang soak theo phiên: 3 phiên, mỗi phiên 1 pending xa giá (phương án P), runner tự chạy; thêm lệnh `session-end` (`docs/proposal/t16_session_soak.md`) | 2026-12-24 | T16, §2.3 |

### 9.2 Còn cần Host
1. Đọc kết quả soak theo phiên T16 sau phiên cuối (2026-12-29 23:00 giờ Việt Nam) và duyệt đóng gate v0.0. Máy cần bật lúc 18:45–23:00 các tối 24/12, 26/12, 29/12.
2. (Tùy chọn) Bỏ chọn "Disable algorithmic trading when the account has been changed" trong terminal Demo 1; worker đã tránh đăng nhập lại, nhưng tùy chọn này vẫn có thể tắt AlgoTrading nếu terminal phải đăng nhập lại.
3. Host tự nhập thông tin XM Demo vào file secret. Agent không nhận mật khẩu qua chat.
