# Moonie v0.0 — Báo cáo POC

| | |
|---|---|
| **Ngày** | 2026-12-24 (soak theo phiên T16: 24/12, 26/12, 29/12, 19:00–23:00 giờ Việt Nam) |
| **Branch** | `v0.0` |
| **Máy** | Ubuntu 22.04, 12 CPU, 15,4 GiB RAM; winehq-staging 12.0~rc3; Python Linux 3.12 (uv); Windows Python 3.12 trong Wine |
| **Broker** | XM Demo 1 (`XMGlobal-MT5 6`, 1:100, 100 USD), Demo 2 (`XMGlobal-MT5 2`, chỉ đọc); MT5 build 6416, portable |
| **Risk cap** | Phương án A (Host chọn 2026-12-24): tối đa 3 USD/lệnh, 5 lệnh market; profile `poc_lifecycle`, chỉ Demo 1 |
| **Kết luận ngắn** | Wine **đạt** mọi test đã chạy, gồm vòng đời lệnh thật trên Demo 1: chống gửi trùng, timeout, crash, restart, stop, kill terminal. Container (T20) không kém native. Mọi test T01–T15, T17–T20 đạt; chưa có test nào FAIL ở lần chạy cuối. Còn **soak theo phiên (T16)**: 3 phiên 19:00–23:00 giờ Việt Nam, phiên cuối 29/12; gate v0.0 đóng hẳn khi cả 3 phiên đạt. |

Cách đọc trạng thái:
- **PASS (Demo)**: đo thật trên XM Demo.
- **PASS (fixture)**: chỉ đạt với `FakeWorker` hoặc `MetaTrader5` giả.
- **RUNNING**: đang chạy, chưa có kết quả.
- **UNVERIFIED**: chưa chạy được; ghi rõ lý do.

Bằng chứng lưu trong `~/moonie-data/reports/` (tên file theo giờ UTC).

## 1. Kết quả từng test

| ID | Nội dung | Trạng thái | Bằng chứng / ghi chú |
|---|---|---|---|
| T01 | Sai login/server → chặn mọi command | **PASS (Demo)** | Worker từ chối khởi động `ACCOUNT_MISMATCH` sau 0,6 s, không mở cổng HTTP (`~/moonie-data/logs/worker-t01-mismatch.log`). |
| T02 | LIVE / SANDBOX / Demo 2 không gửi được lệnh | **PASS (fixture)** + cấu hình thật | Schema chặn ngay khi nạp cấu hình. Máy thật: Demo 2 `execution_enabled=false`. Không gửi lệnh thử vào Demo 2 (theo quy tắc chỉ đọc). |
| T03 | Spread rộng / quote stale → chặn ở worker | **PASS (Demo)** | Trần spread 5 points → `SPREAD_TOO_WIDE`. Giới hạn tuổi quote 1 ms → `QUOTE_STALE` ngay tại worker. Cả hai không mở vị thế (`..._lifecycle.json`, `20261224T052838Z_demo1_extra.json`). |
| T04 | Sizing / lot / R:R / trần lệnh market | **PASS (Demo)** | SL 10 USD → `VOLUME_BELOW_MIN`; 0.02 lot → `LOT_ABOVE_CAP`; R:R 1.0 → `RR_BELOW_MIN`; lệnh market thứ 5 khi trần = 4 → `MARKET_OPEN_LIMIT` (`..._market_cap.json`). Tất cả `sent_to_worker=false`. |
| T05 | Cùng idempotency key gửi 2 lần đồng thời | **PASS (Demo)** | Một lần gửi, lần kia `duplicate=true` cùng ticket; broker chỉ có 1 lệnh. |
| T06 | Gateway chết giữa chừng → reconcile, gửi lại cùng key không trùng | **PASS (Demo)** | (a) Gateway thoát ngay **sau** khi broker nhận lệnh (điểm lỗi có chủ đích `MOONIE_FAULT_CRASH_AFTER_SEND`): khởi động lại → reconcile tìm thấy lệnh qua comment → gửi lại cùng key trả `RECONCILED, duplicate`, broker đúng 1 lệnh (`20261224T045557Z_...`). (b) Kill -9 **trong lúc** đang kiểm tra trước khi gửi → `BLOCKED GATEWAY_RESTARTED`, 0 lệnh. Lần chạy đầu của (b) lộ một lỗi, đã sửa (§7). |
| T07 | Timeout → UNKNOWN → chặn tới khi reconcile | **PASS (Demo)** | Timeout worker 50 ms → `UNKNOWN WORKER_TIMEOUT`; lệnh tiếp → `UNRESOLVED_UNKNOWN`; khởi động lại + reconcile → 0 UNKNOWN, đúng 1 lệnh trên broker (lệnh vẫn tới broker dù đã timeout), sau đó đã hủy. |
| T08 | Stop: hủy pending bot, giữ vị thế + SL, không đụng lệnh Host | **PASS (Demo)** | Bật stop → pending của bot bị hủy; vị thế market của bot giữ nguyên SL; lệnh "Host" giả lập (magic 0) giữ nguyên; lệnh mới → `STOP_ACTIVE`; đóng vị thế vẫn được (`..._extra.json`). |
| T09 | Restart khi stop bật | **PASS (Demo)** | Sau khi khởi động lại Gateway: `stop_on=true`, lệnh mới → `STOP_ACTIVE`. |
| T10 | Kill terminal / mất mạng → chặn, kết nối lại, reconcile | **PASS (Demo)** | Kill -9 terminal (native): lệnh → `DISCONNECTED`; Gateway mở khóa sau **20,7 s** (< 60 s), AlgoTrading vẫn bật (`..._t10.json`). Mất mạng (ngắt mạng container bằng `docker network disconnect`): terminal mất **~61 s** mới báo `connected=false`; có mạng lại thì kết nối lại sau **5 s**. Trong khoảng 61 s đó, lệnh market vẫn bị chặn nhờ giới hạn tuổi quote 10 s; xem §9. |
| T11 | Symbol, hợp đồng, phiên, margin, `order_check`, offset giờ | **PASS (Demo)** | §3, `docs/symbol_mapping.json`. |
| T11b | Comment pending được XM giữ nguyên | **PASS (Demo)** | `orders_get` đọc lại `mn:01MAK6...` đúng như đã gửi. Reconcile dùng comment này để tìm lệnh (T06, T07). |
| T12 | Coverage H4/M15/tick | **PASS (Demo)** | §4. |
| T13 | Đọc lại Parquet khớp nguồn | **PASS (Demo)** | 0 sai lệch trên 3 081 nến M15 và 132 nến H4. |
| T14 | Latency | **PASS (Demo)** (chỉ đo; chưa chốt ngưỡng) | §5: đọc 15–17 ms (p50), lệnh broker ~205 ms. |
| T15 | Tài nguyên; Demo 2 cô lập | **PASS (Demo)** | 2 terminal + 2 worker + Gateway ≈ 1,2 GiB; snapshot Demo 2 không đổi qua 2 lần chạy test lệnh Demo 1. Một lần Demo 2 tự khởi động lại (§6). |
| T16 | Soak theo phiên (#23) | **RUNNING** | Host chỉ giao dịch 19:00–23:00 giờ Việt Nam, không giữ lệnh qua đêm, nên soak 72 h được thay bằng 3 phiên thật (24/12, 26/12, 29/12). Đã có: (a) soak liên tục 2,0 h (05:25–07:25 UTC, 121 mẫu, 0 lỗi, worker p50 22 ms, RAM cao nhất 727 MiB lúc thu dữ liệu); (b) phiên thử 5 phút: sẵn sàng 10,4 s, offset OK, pending đặt rồi `session-end` hủy → `FLAT`, tắt sạch (`~/moonie-data/session_soak/check-20261224T0730Z_summary.json`). Phiên 1 (24/12): **PASS**. Bật 18:45 và đặt pending lúc 19:00; bị ngắt lúc 19:23 vì Host đăng xuất desktop (không phải lỗi Moonie). Chạy lại lúc 19:31: tự dọn pending tồn bằng `session-end` → `FLAT`, sẵn sàng 12,3 s, offset OK. Tới 23:00 có 209 mẫu, 0 lỗi, tick không lần nào cũ > 10 s, RAM cao nhất 400 MiB, worker p50 22 ms; `session-end` hủy pending → `FLAT` trong 0,6 s, tắt sạch. Phiên 2 (26/12) và 3 (29/12) chưa chạy. Kết quả từng phiên: `~/moonie-data/session_soak/<ngày>_summary.json`. |
| T17 | `live.json` bị từ chối trước khi mở file | **PASS (fixture)** | |
| T18 | `NOT_OWNER`, giới hạn sửa 3 lần/60 s | **PASS (Demo)** | Sửa lần 2 trong 60 s → `MODIFY_LIMIT`, SL trên broker giữ giá trị lần 1. Bot sửa hoặc hủy lệnh "Host" giả lập (magic 0, đặt thẳng qua worker) → `NOT_OWNER` cả hai, lệnh không đổi. Chưa thử với lệnh Host thật đặt bằng tay. |
| T19 | Một lệnh/symbol | **PASS (Demo)** | `DUPLICATE_EXPOSURE`, không gửi. |
| T20 | Worker + terminal trong container | **PASS (Demo, chỉ đo)** | §5. Latency bằng native, RAM thấp hơn, tự kết nối lại sau 9,5 s. Image `moonie-t20:wine12rc3`, `docker/t20/`. |
| B7 | AlgoTrading tắt → không gửi | **PASS (Demo)** | `TERMINAL_TRADE_DISABLED`, `sent_to_worker=false`. |
| B1/§2.6 | Offset giờ server | **PASS (Demo)** | Gateway đo lại mỗi lần reconcile; trạng thái `OK` (+2 h = NY+7). |

Kiểm tra chất lượng: 118 test tự động pass; `ruff` + `mypy --strict` sạch; CI GitHub Actions. Kịch bản test trên Demo: `scripts/demo_lifecycle.py` (18/18 PASS lần cuối, `20261224T050244Z_demo1_lifecycle.json`), `scripts/demo_extra.py` (4/4 PASS), `scripts/demo_t10.py`.

## 2. Kiến trúc đã chạy

- Linux Gateway (FastAPI, `127.0.0.1:18800`, bearer token, SQLite WAL) ↔ HTTP loopback ↔ `mt5_worker` (Windows Python trong Wine, một luồng MT5) ↔ terminal portable `C:\MT5\demo1`, `C:\MT5\demo2` trong prefix `~/.wine-moonie-xmdemo`.
- Prefix `~/.wine` và `~/.mt5` của Host không bị động tới.
- Lệnh thật đi qua đủ các lớp: Gateway (cấu hình, quyền, risk, ghi intent trước khi gửi) → worker (định danh, magic, trần lot, giá và spread ngay lúc gửi, `order_check`) → MT5.

## 3. Hợp đồng GOLD, `order_check`, phiên (T11)

| Số đo | Giá trị |
|---|---|
| Symbol | `GOLD` (`Derivatives\Spot Metals\GOLD`) |
| Contract / min lot / step / max | 100 oz / 0.01 / 0.001 / 50 |
| Khớp lệnh | Market, chỉ IOC; stops/freeze level 0 |
| Margin 0.01 lot | 36,33 USD (≈ 36 % tài khoản 100 USD) |
| `order_check` BUY 0.01, SL 5 USD | retcode 0, margin level 275 % |
| Spread | ~45–51 points (0,45–0,51 USD) |
| Offset giờ server | +2 h = NY+7 |
| Lịch phiên (giờ server) | Thứ Hai 01:00 → thứ Sáu 23:59; nghỉ mỗi ngày 00:00–01:00 |
| Lễ | Thứ Sáu Tuần Thánh đóng ~73 h; 24/12 và 31/12 đóng sớm ~17:45 UTC |

## 4. Dữ liệu (T12, T13)

| | M15 | H4 | Tick |
|---|---|---|---|
| Lấy được | 100 000 nến, 2022-09-29 → nay | 24 142 nến, 2001-06-03 → nay | ~290 000/ngày |
| Trùng / sai thứ tự / lệch lưới / OHLC sai | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 |

Phát hiện:
1. **M15 chỉ có cửa sổ trượt 100 000 nến** ("Max bars" của terminal): nến cũ tự rơi khỏi terminal. Moonie phải tự lưu và thu đều đặn; soak đang thu bù mỗi 30 phút.
2. **H4 trước 2013-05-09 là nến ngày.** H4 thật bắt đầu từ 2013-05-09.
3. Hỏi một khoảng không có dữ liệu vẫn nhận về 1 nến nằm ngoài khoảng; collector đã lọc. Nến đang hình thành bị loại.
4. Một truy vấn ~70 000 nến bị từ chối → collector chia nhỏ truy vấn.

## 5. Latency và tài nguyên (T14, T15, T20)

| Chặng | p50 | p95 | p99 |
|---|---|---|---|
| Linux → worker `/health` (native) | 15–17 ms | 17–28 ms | ~30 ms |
| Linux → worker `/tick` (native) | 16–17 ms | 19–29 ms | ~31 ms |
| Linux → Gateway `/health` | 75 ms | 89 ms | 95 ms |
| Lệnh market/pending tới broker (log terminal) | ~205 ms | | |

- Lệnh đi qua máy chủ truy cập SG của XM, ping ~204 ms; đây là phần lớn thời gian gửi lệnh.
- Mỗi lượt gọi worker mất tối thiểu ~15 ms, có vẻ do độ phân giải timer của Python trong Wine. Với M15/H4 thì không đáng kể; kênh đẩy giá vẫn hoãn.

| Cấu hình | CPU | RAM |
|---|---|---|
| 1 terminal + worker + Gateway (native) | ~5 % | ~0,55 GiB + ~0,2 GiB hạ tầng Wine |
| 2 terminal + 2 worker + Gateway | ~12 % | ~1,2 GiB |
| Container T20 (terminal + worker + Xvfb + wineserver) | ~8 % | 371 MiB (container chưa tải lại `bases/`, nên so RAM chưa tương đương) |

T20 so với native, đo cùng lúc, 300 lần mỗi chặng: p50 16,8 ms ở cả hai; p99 31 ms (container) và 30 ms (native). Kill terminal trong container → kết nối lại sau 9,5 s. Kết luận: container **không kém** native ở các số đo này. Theo quyết định #8, việc có dùng container cho execution sẽ quyết ở v0.1.

## 6. Quan sát chưa giải thích hết

- **Demo 2 tự khởi động lại một lần** (11:59 giờ VN) khi tôi kill process trong cùng prefix Wine. Trong lần đó kịch bản kill nhầm process worker Demo 1, vì mẫu tìm pid khớp cả dòng lệnh worker; lỗi đã sửa.
  - Worker Demo 2 tự kết nối lại, không có lệnh nào.
  - Ở lần chạy T10 sạch, Demo 2 giữ nguyên pid.
  - Đề xuất v0.1: mỗi tài khoản một prefix Wine riêng (B11 ban đầu cũng định như vậy), để lỗi của prefix này không lan sang tài khoản khác.
- Terminal MT5 build 6416 có MCP server riêng ở `127.0.0.1:22346`. Terminal thứ hai báo `bind error`; không ảnh hưởng Moonie, nhưng cần biết khi chạy nhiều terminal.
- Log terminal có dòng "outdated server build - must be at least 5830" (server XM build 5660), nhưng vẫn đăng nhập và giao dịch bình thường.

## 7. Lỗi tìm ra khi chạy trên broker thật và đã sửa

| Lỗi | Hậu quả | Sửa (commit) |
|---|---|---|
| Worker gọi `initialize(login=...)` cả khi terminal đã đúng tài khoản | MT5 tự tắt AlgoTrading (terminal bật "tắt algo khi đổi tài khoản"), nên bot không gửi được lệnh | Gắn vào terminal trước, chỉ đăng nhập khi terminal đang ở tài khoản khác (`ba6f8ca`) |
| Intent `NEW` bị bỏ lại khi Gateway chết trước lúc gửi | Gửi lại cùng key thì kẹt mãi ở "NEW" | Reconcile đóng intent đó thành `BLOCKED GATEWAY_RESTARTED` (`b913b5d`) |
| `/reconcile` trả 500 khi worker đang kết nối lại | Thông báo khó hiểu (dù tài khoản vẫn khóa, an toàn) | 503 kèm "still locked" (`5bd73be`) |
| Kiểm tra offset giờ chỉ được gọi trong test | Gateway thật luôn báo `UNMEASURED` | Reconcile đo offset mỗi lần (re)connect (`eab31d3`) |
| Coverage kiểm tra lưới H4 theo UTC | Báo sai toàn bộ nến H4 | Kiểm tra theo giờ server (`d2d13f2`) |

## 8. Sai khác so với Demo / profile mục tiêu

- Demo 100 USD: margin 0.01 lot chiếm ~36 %. Profile 1 % chặn gần hết lệnh market (`VOLUME_BELOW_MIN`), nên vòng đời lệnh market chạy với profile `poc_lifecycle` (3 USD). Profile này không phải profile giao dịch.
- Đã dùng đủ 5/5 lệnh market của risk cap A: mất tổng 2,83 USD (số dư 97,17 USD), chủ yếu do spread.
- Demo và Live có thể khác nhau về spread, khớp lệnh và lịch phiên.

## 9. Giới hạn của kết luận

1. **T16 soak theo phiên đang chạy**; chưa được tính PASS. Soak chỉ phủ khung 19:00–23:00 giờ Việt Nam; hệ thống không được kiểm cho chạy liên tục nhiều ngày, nên nếu sau này đổi sang giao dịch 24/7 thì phải soak lại.
2. Lệnh Host trong T08/T18 là lệnh giả lập (magic 0, gửi thẳng qua worker), không phải lệnh anh đặt bằng tay. Mất mạng được thử trên terminal chạy trong container, không phải bản native.
   - Khi mất mạng, terminal mất ~61 s mới báo mất kết nối, và trong lúc đó `account_info` vẫn trả số liệu cũ.
   - Lệnh market được giới hạn tuổi quote (10 s) chặn. Lệnh pending gửi vào khoảng đó sẽ thành UNKNOWN và chặn lệnh mới cho tới khi reconcile.
   - Đề xuất v0.1: health dùng thêm tuổi tick để báo sớm.
3. "Thị trường đóng" và "giá cũ" chưa được phân biệt trong code (cả hai đều chặn). Việc này để cho v0.1.
4. Ngưỡng latency chưa chốt; chưa có retention cho log.
5. Worker không tự thử lại nếu lần kết nối đầu tiên khi khởi động thất bại; cần trình giám sát (systemd hoặc container restart) khởi động lại nó.

## 10. Kết luận kiến trúc

- **Wine (staging 12.0~rc3) + Windows Python + MT5 portable: đạt** cho kết nối, dữ liệu, vòng đời lệnh, chống gửi trùng, phục hồi sau crash/timeout/kill terminal trên XM Demo. Chờ soak theo phiên để kết luận về độ ổn định trong khung giờ giao dịch.
- **Container (T20):** không kém native ở latency và kết nối lại.
- **Phương án dự phòng Windows host/VM:** chưa cần, chưa thử.
- **Gate v0.0 → v0.1:**
  - Phần dữ liệu/replay và phần phụ thuộc gateway có thể bắt đầu, với điều kiện soak T16 đạt.
  - Nếu soak lộ lỗi, các phần phụ thuộc gateway sẽ chờ sửa.

## 11. Đang chạy và cách dừng

- Xvfb: container `moonie-xvfb` (`DISPLAY=:99`, socket `/tmp/.X11-unix/X99`).
- Runner soak theo phiên (`scripts/session_soak.py`, pid trong `~/moonie-data/session_soak/runner.pid`): tự bật terminal Demo 1, worker, Gateway lúc 18:45 và tắt chúng sau 23:00 giờ Việt Nam các tối 24/12, 26/12, 29/12. Ngoài phiên không có process Moonie nào chạy.
- Runner chạy là user service `moonie-session-soak` (linger bật, không chết khi đăng xuất). Dừng: `systemctl --user stop moonie-session-soak`. Nếu đang trong phiên: `moonie session-end demo1`, rồi `pkill -f "moonie gateway serve"`; `pkill -f "moonie.mt5_worker --terminal C:.MT5.demo1"`.
- Soak 72 h cũ đã dừng (dữ liệu giữ trong `~/moonie-data/soak/`).
- Dừng Xvfb: `docker rm -f moonie-xvfb`.

## 12. Tái lập

Xem `docs/poc_v0_0_setup.md`.
