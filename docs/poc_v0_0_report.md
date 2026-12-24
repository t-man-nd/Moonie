# Moonie v0.0 — Báo cáo POC

| | |
|---|---|
| **Ngày** | 2026-12-24 |
| **Branch** | `v0.0` |
| **Máy** | Ubuntu 22.04, 12 CPU, 15,4 GiB RAM; winehq-staging 12.0~rc3; Python Linux 3.12 (uv); Windows Python 3.12 trong Wine |
| **Broker** | XM Demo 1 (`XMGlobal-MT5 6`, 1:100, 100 USD), Demo 2 (`XMGlobal-MT5 2`, chỉ đọc); MT5 terminal build 6416, portable |
| **Kết luận ngắn** | Phần **chỉ đọc** trên Wine **đạt**: kết nối, định danh, dữ liệu, replay, latency, tài nguyên, cô lập 2 terminal. Phần **gửi lệnh trên broker** **chưa có bằng chứng (UNVERIFIED)**: AlgoTrading trong terminal Moonie đang tắt và risk cap §5 chưa được chọn. Gate v0.0 **chưa đóng**. |

Cách đọc trạng thái:
- **PASS (Demo)**: đo thật trên XM Demo.
- **PASS (fixture)**: chỉ đạt với `FakeWorker` hoặc `MetaTrader5` giả. Đây chưa phải bằng chứng từ broker.
- **UNVERIFIED**: chưa chạy được trên Demo; ghi rõ lý do.

Chưa có mục nào FAIL.

## 1. Kết quả từng test

| ID | Nội dung | Trạng thái | Bằng chứng / ghi chú |
|---|---|---|---|
| T01 | Sai login/server → chặn mọi command | **PASS (Demo)** + fixture | Worker trỏ vào terminal Demo 1 với login sai trong cấu hình → từ chối khởi động `ACCOUNT_MISMATCH` sau 0,6 s, không mở cổng HTTP. Log `~/moonie-data/logs/worker-t01-mismatch.log`. Test `test_t01_refuses_to_start_on_wrong_account`. |
| T02 | LIVE / SANDBOX / Demo 2 không gửi được lệnh | **PASS (fixture)**, cấu hình thật đã kiểm | Schema chặn ngay khi nạp cấu hình (`test_config`, `test_gateway_access`). Trên máy thật: `moonie health demo2` → `execution_enabled=false`. Không gửi lệnh thử vào Demo 2 (theo quy tắc chỉ đọc). |
| T03 | Quote stale / spread rộng → chặn mở; hủy vẫn được | PASS (fixture) · Demo **UNVERIFIED** | Worker kiểm tra giá ngay lúc gửi (`test_worker_checks_before_order_send`, `test_cancel_skips_quote_check`). Cần AlgoTrading. |
| T04 | Volume / lot cap / margin / R:R / bộ đếm risk → reason code | PASS (fixture) · Demo **một phần** | `order_check` thật (§3): worker chặn lệnh 0.02 lot `LOT_ABOVE_CAP` trước MT5. Các reason khác chỉ có fixture. |
| T05 | Hai request cùng idempotency key → ≤ 1 lệnh | PASS (fixture) · Demo **UNVERIFIED** | `test_gateway_orders`. Cần gửi pending thật. |
| T06 | Kill Gateway giữa chừng → reconcile, không trùng | PASS (fixture) · Demo **UNVERIFIED** | `test_gateway_recovery`. |
| T07 | Timeout → UNKNOWN → chặn tới khi reconcile | PASS (fixture qua HTTP thật) · Demo **UNVERIFIED** | `test_e2e_send_timeout_becomes_unknown_then_reconciles` (HTTP thật, MT5 giả). |
| T08 | Stop: chặn mở, cho hủy, giữ SL, không đụng lệnh Host | PASS (fixture) · Demo **UNVERIFIED** | `test_gateway_stop_owner`. |
| T09 | Restart khi stop bật → vẫn khóa, giữ bộ đếm | PASS (fixture) · Demo **UNVERIFIED** | `test_gateway_recovery`. |
| T10 | Mất mạng / kill terminal → health báo, reconcile lại | Fixture một phần · Demo **UNVERIFIED** | `test_e2e_worker_down_blocks`. Chưa kill terminal thật: đợi quyết định chạy headless (#15). |
| T11 | Symbol, hợp đồng, phiên, margin/profit, `order_check`, offset giờ | **PASS (Demo)** | §3 và `docs/symbol_mapping.json`. Snapshot `~/moonie-data/snapshots/symbol_info/20261224T030240Z_demo1_GOLD.json`; `order_check` `~/moonie-data/reports/20261224T034640Z_demo1_order_check.json`. |
| T11b | Comment của pending có được XM giữ nguyên | **UNVERIFIED** | Cần đặt pending thật. |
| T12 | Coverage H4/M15/tick | **PASS (Demo)** | §4. Báo cáo `~/moonie-data/reports/20261224T03*_demo1_collect.json`. |
| T13 | Đọc lại Parquet khớp nguồn | **PASS (Demo)** | 3 081 nến M15 trên 42 ngày và 132 nến H4 trên 41 ngày rải đều: **0 sai lệch**, 0 nến thiếu. Có 1 nến M15 "thừa" trong kho, giải thích ở §4. Báo cáo `..._replay_check.json`. |
| T14 | Latency theo chặng | Chặng đọc **PASS (Demo)** · chặng lệnh **UNVERIFIED** | §5. Chưa có ngưỡng latency được chốt; số đo nằm rất xa ngưỡng quote stale 10 s. |
| T15 | Tài nguyên; Demo 2 chỉ đọc, cô lập | Tài nguyên **PASS (Demo)** · cô lập khi có lệnh **UNVERIFIED** | §5. Hai terminal + hai worker + Gateway ≈ 1,2 GiB < ngưỡng 3 GiB. Phần "gửi lệnh qua Demo 1, Demo 2 không đổi" cần gửi lệnh. |
| T16 | Soak 72 h | **UNVERIFIED** | Chưa chạy; cần quyết định headless (#15). |
| T17 | Trỏ tới `live.json` → từ chối trước khi mở file | **PASS (fixture)** | `test_t17_live_json_refused_before_open`, `test_config`. |
| T18 | `NOT_OWNER`, giới hạn sửa 3 lần/60 s | PASS (fixture) · Demo **UNVERIFIED** | `test_gateway_stop_owner`, worker chặn `NOT_OWNER` trước MT5. |
| T19 | `DUPLICATE_EXPOSURE` | PASS (fixture) · Demo **UNVERIFIED** | `test_gateway_orders`. |
| T20 | Worker + terminal trong container | **UNVERIFIED** | Chưa làm. Docker hoãn tới v0.1 (#8); hiện chạy native. |
| B7 | AlgoTrading tắt → không gửi được | **PASS (Demo)** | `moonie submit demo1 ... LIMIT 0.01 @3500` → `BLOCKED TERMINAL_TRADE_DISABLED`, `sent_to_worker=false`. |

Kiểm tra chất lượng: 111 test tự động pass; `ruff` và `mypy --strict` sạch; CI GitHub Actions. Đã thử cố ý làm hỏng 6 kiểm tra an toàn, mỗi lần đều có test báo lỗi (plan §7.1).

## 2. Kiến trúc đã chạy

- Linux Gateway (FastAPI, `127.0.0.1:18800`, bearer token, SQLite WAL) ↔ HTTP loopback ↔ `mt5_worker` (Windows Python trong Wine, một luồng MT5, `127.0.0.1:18801/18802`) ↔ terminal portable `C:\MT5\demo1`, `C:\MT5\demo2` trong prefix `~/.wine-moonie-xmdemo`.
- Prefix `~/.wine` và `~/.mt5` của Host không bị động tới.
- Khi khởi động, Gateway reconcile từng tài khoản. Tài khoản không có worker thì bị khóa (Demo 2 lúc chưa chạy worker: "stays locked").

## 3. Hợp đồng GOLD và `order_check` (T11)

| Số đo | Giá trị |
|---|---|
| Symbol | `GOLD` (`Derivatives\Spot Metals\GOLD`) |
| Contract / min lot / step / max | 100 oz / 0.01 / 0.001 / 50 |
| Tick value | 1 USD mỗi 0.01 giá cho 1 lot; 0.01 lot mất 1 USD cho mỗi 1 USD giá |
| Khớp lệnh | Market, chỉ IOC; stops/freeze level 0 |
| Margin 0.01 lot | 36,33–36,34 USD (≈ 36 % tài khoản 100 USD) |
| `order_check` BUY market 0.01 lot, SL 5 USD | retcode 0 "Done", margin 36,33, margin free 63,67, margin level 275 % |
| `order_check` BUY LIMIT xa giá 100 USD | retcode 0, margin 0 (pending chưa giữ margin) |
| Lệnh 0.02 lot | worker chặn `LOT_ABOVE_CAP`, không gọi MT5 |
| Spread lúc đo | ~51 points (0,51 USD) |
| Offset giờ server | +2 h đo được = công thức New York + 7 |
| Lịch phiên (giờ server, suy từ 100 000 nến M15 và tick) | Thứ Hai 01:00 → thứ Sáu 23:59. Nghỉ mỗi ngày **00:00–01:00** (779 lần; 63 lần nghỉ 23:00–00:00). Tick xác nhận khoảng trống ~1 h mỗi ngày. |
| Ngày lễ quan sát được | Thứ Sáu Tuần Thánh (đóng ~73 h), 24/12 và 31/12 đóng sớm (~17:45 UTC, mở lại 06:00 UTC ngày 26/12 và 2/1) |

Hệ quả cho risk (§5 plan): với profile 1 % trên 100 USD, SL chỉ được cách khoảng 1 USD giá, xấp xỉ 2 lần spread. Hầu hết lệnh GOLD market sẽ bị chặn `VOLUME_BELOW_MIN`. Kết quả này hợp lệ, nhưng vì vậy cần Host chọn A/B/C để có bằng chứng vòng đời lệnh.

## 4. Dữ liệu (T12, T13)

Layout `~/moonie-data/raw/{bars,ticks}/broker=XM/symbol=GOLD/...` theo plan §4. Mỗi dòng có `server_time`, `open_time_utc`/`close_time_utc` (hoặc `time_utc`), `ingest_at`, `available_at` (null vì là dữ liệu tải bù), `source`. Tổng dung lượng 55 MB.

| | M15 | H4 | Tick |
|---|---|---|---|
| Lấy được | 100 000 nến, 2022-09-29 → 2026-12-24 | 24 142 nến, 2001-06-03 → 2026-12-23 | 910 330 tick (21–24/12) |
| Trùng / sai thứ tự / lệch lưới / OHLC sai | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 crossed/zero, 0 sai thứ tự |
| Thời gian thu | 2,5 s (16 truy vấn) | 4,2 s (14 truy vấn) | ~4,5 s/ngày, ~4,3 MB Parquet/ngày |

Phát hiện:
1. **M15 chỉ có cửa sổ trượt 100 000 nến**: đây là "Max bars" của terminal. Khi T13 chạy, nến cũ nhất (2022-09-29 08:00) đã rơi khỏi terminal; Parquet vẫn còn giữ nó. Muốn có lịch sử M15 dài, Moonie phải tự lưu và thu đều đặn. Chưa thử tăng "Max bars" (`TBD`).
2. **H4 trước 2013-05-09 là nến ngày**: ~260 nến/năm, mỗi nến cách nhau 24 h. Dữ liệu H4 thật bắt đầu từ 2013-05-09 (~1 540 nến/năm từ 2014). Dữ liệu trước đó không được dùng như H4.
3. Truy vấn một khoảng rỗng vẫn trả về 1 nến **nằm ngoài** khoảng hỏi. Collector lọc theo thời gian (2 nến bị loại khi thu).
4. Nến đang hình thành bị loại; chỉ lưu nến đã đóng.
5. Truy vấn ~70 000 nến một lần → `Invalid params`. Collector chia mỗi lần 120 ngày (M15) và 720 ngày (H4).
6. Nến H4 căn theo nửa đêm giờ server (21:00/22:00 UTC), không theo UTC.

T13: các nến đã lưu khớp hoàn toàn với lần truy vấn mới (thời gian, OHLC, tick volume, spread, real volume). Riêng nến "thừa" là nến đã rơi khỏi cửa sổ 100 000 nến nói ở phát hiện 1.

Quota: collector dừng thu tick khi thư mục tick vượt `--tick-quota-gb` (mặc định 5 GB). Chưa có retention cho log (xem §7).

## 5. Latency và tài nguyên (T14, T15)

Đo 500 lần mỗi chặng, chỉ đọc, phiên đang mở (`~/moonie-data/reports/20261224T035131Z_demo1_bench.json`):

| Chặng (ms) | p50 | p95 | p99 | max |
|---|---|---|---|---|
| Linux → worker `/health` | 15,2 | 16,9 | 28,6 | 29,7 |
| Linux → worker `/tick/GOLD` (gồm `symbol_info_tick`) | 16,0 | 29,0 | 30,7 | 35,9 |
| Linux → worker `/symbol/GOLD` | 15,6 | 19,2 | 30,4 | 39,5 |
| Linux → worker `/snapshot` (orders + positions) | 15,4 | 17,2 | 28,9 | 42,2 |
| Linux → Gateway `/health/demo1` (gọi worker nhiều lần) | 75,5 | 89,1 | 94,8 | 102,2 |

- Mỗi lượt gọi worker mất ít nhất ~15 ms. Nhiều khả năng đây là độ phân giải timer của Windows Python trong Wine, không phải MT5 (`/health` gần như không làm gì mà cũng mất 15 ms). Với chiến lược M15/H4 thì không đáng kể. Kênh đẩy giá vẫn hoãn (#5).
- Round-trip gửi lệnh: **UNVERIFIED**.

Tài nguyên, trung bình trong 60 s:

| Cấu hình | CPU | RAM (RSS) |
|---|---|---|
| 1 terminal + 1 worker + Gateway | ~5 % một lõi | 545 MiB (+ ~150–200 MiB hạ tầng Wine của prefix) |
| 2 terminal + 2 worker + Gateway | ~12 % | 978 MiB (+ hạ tầng Wine) ≈ 1,2 GiB |

Ước tính thô: mỗi tài khoản thêm khoảng 0,4–0,45 GiB. Máy 15 GiB chạy được nhiều terminal; con số chính xác cần đo khi có lệnh và soak.

Cô lập Demo 2 (B11): terminal riêng `C:\MT5\demo2` (copy, bỏ thông tin đăng nhập của Demo 1), worker riêng cổng 18802, tự đăng nhập từ `demo.json#1`. Định danh khớp `XMGlobal-MT5 2`. Gateway reconcile được và `execution_enabled=false`. Hai worker chạy song song không ảnh hưởng nhau (0 lệnh, 0 vị thế ở cả hai tài khoản).

## 6. Sai khác so với Demo / profile mục tiêu

- Demo 100 USD: margin 0.01 lot chiếm ~36 %, nên mỗi lúc chỉ mở được 1 vị thế; profile 1 % chặn gần hết lệnh market.
- Demo và Live có thể khác nhau về spread, khớp lệnh và lịch phiên. Lịch nghỉ và lễ ở trên là của server Demo.

## 7. Giới hạn của kết luận

1. **Vòng đời lệnh broker chưa được chứng minh** (T03–T10, T11b, T15 phần lệnh, T18, T19). Bảo vệ chống gửi trùng, timeout → UNKNOWN và stop mới chỉ đạt ở fixture, trong đó có một luồng HTTP thật Gateway → worker → MT5 giả.
   - Đang bị chặn bởi: (a) nút AlgoTrading trong terminal `C:\MT5\demo1` của prefix Moonie vẫn tắt (đo lại 2026-12-24 03:5x UTC: `trade_allowed=false`); (b) risk cap §5 A/B/C chưa được chọn (#17).
2. Soak 72 h (T16), mất mạng / kill terminal thật (T10), container (T20): chưa chạy.
3. Chưa xử lý trạng thái "thị trường đóng cửa" khác "giá cũ" trong code: hiện cả hai đều ra `QUOTE_STALE`. Như vậy là an toàn (đều chặn), nhưng health chưa phân biệt được. Lịch phiên đo được ở §3 đủ để làm việc này trong v0.1.
4. Chưa có retention cho log; log worker nhỏ (chỉ INFO, không ghi nội dung request).
5. Ngưỡng latency chưa được chốt; T14 chỉ ghi số đo.

## 8. Kết luận kiến trúc

- **Wine (staging 12.0~rc3) + Windows Python + MT5 portable**: đạt cho mọi phần chỉ đọc. Chưa đủ bằng chứng cho phần gửi lệnh. Chưa thấy dấu hiệu cần chuyển sang Windows host/VM.
- **Phương án dự phòng (Windows host/VM)**: chưa thử, nên chưa kết luận.
- Gate v0.0 → v0.1:
  - Phần **không phụ thuộc gửi lệnh** có thể bắt đầu với dữ liệu đã thu (đã ghi nhãn): collector, replay (xem `docs/replay_v0_1_proposal.md`).
  - Phần **phụ thuộc gateway gửi lệnh** chưa được chuyển sang v0.1.

## 9. Việc cần để đóng gate v0.0

1. **Host:** bật AlgoTrading trên cửa sổ MT5 mở từ `C:\MT5\demo1` (prefix `~/.wine-moonie-xmdemo`), không phải cửa sổ của `~/.wine`. Sau đó chạy `moonie gateway serve` và `moonie build-confirm demo1`.
2. **Host:** chọn risk cap A/B/C (đề xuất A: tối đa 3 USD/lệnh, 5 lệnh market, còn lại dùng pending xa giá).
3. Agent chạy T03–T10, T11b, T15 (phần lệnh), T18, T19 trên Demo 1, rồi T10 và soak T16 sau khi chốt cách chạy headless.

## 10. Tái lập

Xem `docs/poc_v0_0_setup.md`. Các lệnh đã dùng:
```
moonie worker run demo1 | demo2
moonie probe demo1 GOLD
moonie order-check demo1 GOLD --sl-usd 5
moonie collect demo1 GOLD --tf M15 --from 2022-01-01 --tick-days 3
moonie collect demo1 GOLD --tf H4 --from 2001-01-01
moonie replay-check demo1 GOLD --tf M15,H4 --sample-days 40
moonie gateway serve ; moonie bench demo1 GOLD -n 500 --window-s 60
```
