# Đề xuất Historical Replay cho v0.1

| | |
|---|---|
| **Trạng thái** | `PROPOSED` (chờ Host duyệt) |
| **Ngày** | 2026-12-24 |
| **Căn cứ** | Brief v0.0 §6; kết quả T12/T13 trong `docs/poc_v0_0_report.md` §4 |

Replay là phát lại dữ liệu lịch sử để backtest. Rollback (quay về phiên bản code/config/policy trước) là việc khác, không nằm trong đề xuất này.

## 1. Dữ liệu cần lưu

| Loại | Nguồn | Phạm vi dùng được (đo 2026-12-24) | Ghi chú |
|---|---|---|---|
| M15 GOLD | `copy_rates_range` | 2022-09-29 → nay | Terminal chỉ giữ 100 000 nến gần nhất → **thu mỗi ngày**, không để mất đầu cũ |
| H4 GOLD | `copy_rates_range` | **2013-05-09** → nay | Trước đó là nến ngày nằm trong khung H4: đánh dấu `quality=daily_as_h4`, không dùng cho chiến lược H4 |
| Tick GOLD | `copy_ticks_range` | Vài ngày gần nhất (thu thêm hằng ngày) | ~290 000 tick, ~4,3 MB/ngày; dùng để phân xử SL/TP trong nến (§5) |
| Snapshot hợp đồng | `symbol_info` | Mỗi ngày + mỗi lần build terminal đổi | Spread, swap, contract size, lot step có thể đổi theo thời gian |

Schema giữ như v0.0 (`src/moonie/collector.py`):
- Nến: `server_time`, `open_time_utc`, `close_time_utc`, OHLC, `tick_volume`, `spread`, `real_volume`, `ingest_at`, `available_at`, `source`.
- Tick: `server_time_msc`, `time_utc`, bid/ask/last, volume, flags, `ingest_at`, `available_at`, `source`.

Mọi thời gian lưu bằng UTC; `server_time` giữ nguyên để đối chiếu với MT5. Chỉ khi hiển thị mới đổi sang giờ Việt Nam.

## 2. `available_at`

- Dữ liệu thu trực tiếp (collector chạy theo lịch): `available_at` = thời điểm collector đọc được nến **đã đóng**.
- Dữ liệu tải bù: `available_at = null`. Khi replay, dùng giả định `available_at = close_time_utc + độ trễ_giả_định` (đề xuất 2 s, tham số của bộ replay), và ghi giả định này vào kết quả backtest.
- Bộ replay **không bao giờ** đưa ra một nến trước `available_at` (hoặc trước thời điểm giả định nói trên).

## 3. Coverage và dataset version

- Mỗi lần thu sinh một báo cáo coverage (đã có ở v0.0): trùng, sai thứ tự, lệch lưới giờ server, OHLC sai, khoảng trống phân loại theo cuối tuần / nghỉ trong ngày / lễ hoặc sự cố.
- **Dataset manifest** (mới): danh sách partition kèm số dòng và SHA-256 của từng file Parquet, khoảng thời gian, phiên bản collector, build terminal, snapshot hợp đồng đã dùng.
  - Hash của manifest là `dataset_id`.
  - Mỗi kết quả backtest ghi `dataset_id`, nên không thể so hai backtest chạy trên hai bộ dữ liệu khác nhau mà không biết.
- Khoảng trống "lễ hoặc sự cố" giữ nguyên là khoảng trống, không nội suy giá giả.

## 4. Thứ tự phát lại và chống nhìn trước

- Một dòng thời gian sự kiện duy nhất, sắp theo `available_at` (hoặc giả định ở §2). Khi trùng thời điểm, xếp theo thứ tự cố định: tick → đóng M15 → đóng H4.
- Strategy chỉ nhận nến đã đóng. Nến H4 chỉ xuất hiện sau khi nến M15 cuối cùng của nó đóng; không lộ nến H4 đang hình thành.
- Indicator tính lại tăng dần trên dữ liệu đã phát. Không tính trước trên toàn bộ chuỗi rồi cắt ra.
- Có test tự động: đổi giá của mọi nến **sau** thời điểm t thì quyết định tại t không được thay đổi.

## 5. Khớp lệnh mô phỏng

- Strategy và Risk dùng **cùng contract** với Demo (`worker_api.OrderRequest`, reason code). Execution adapter của simulator chỉ mô phỏng, không có quyền gửi broker order: không import `HttpWorker`, và có test kiểm tra điều này.
- Lệnh market: khớp ở bid/ask của tick đầu tiên sau `available_at`. Nếu không có tick: giá open của nến kế tiếp cộng spread của nến đó, và ghi `fill_source`.
- Pending và SL/TP: chạm khi giá trong nến vượt qua mức, có tính spread (BUY đóng ở bid, SELL đóng ở ask).
- **SL và TP cùng nằm trong một nến:**
  1. Có tick → dùng tick để biết mức nào chạm trước.
  2. Không có tick → giả định **SL chạm trước** (bi quan), đánh dấu lệnh `ambiguous_bar=true`, và báo số lệnh như vậy trong kết quả. Có thể xem thêm phiên bản lạc quan để biết khoảng sai số, nhưng không dùng làm kết quả chính.
- Không cho khớp ở mức giá nằm ngoài high/low của nến, hoặc trong khoảng thị trường đóng cửa (lịch phiên ở report §3).
- Chi phí: spread theo dữ liệu, swap và commission theo snapshot hợp đồng tại ngày đó.

## 6. Việc của v0.1 (đề xuất)

1. Lịch thu tự động mỗi ngày (M15, H4, tick) + manifest + retention/quota cho tick và log.
2. Bộ replay theo §4 và adapter khớp lệnh theo §5, kèm các test chống nhìn trước và test "không gửi được broker".
3. Phân biệt `MARKET_CLOSED` với `QUOTE_STALE` theo lịch phiên đo được.
4. Thử tăng "Max bars" của terminal để lấy M15 dài hơn (chỉ đọc).

Phần v0.1 phụ thuộc gateway gửi lệnh chỉ bắt đầu sau khi gate v0.0 về vòng đời lệnh đạt.
