# Proposal: Thay soak 72 h (T16) bằng soak theo phiên 19:00–23:00 giờ Việt Nam

| | |
|---|---|
| **Trạng thái** | `APPROVED` (Host, 2026-12-24: phương án P, 3 phiên, runner tự chạy) |
| **Ngày** | 2026-12-24 |
| **Phạm vi** | v0.0: `docs/poc_v0_0_plan.md` (T16, §9), `src/moonie/` (lệnh đóng phiên), `scripts/` (runner soak theo phiên), `docs/poc_v0_0_report.md` |
| **Liên quan** | `docs/poc_v0_0_plan.md` T10, T16, quyết định #15 |

---

## 1. Tóm tắt

- Host chốt ngày 2026-12-24: **chỉ giao dịch 19:00–23:00 giờ Việt Nam**, **không giữ lệnh qua đêm**.
- Soak 72 h giả định hệ thống chạy 24/7 nên không còn hợp. Thay bằng soak theo phiên: 3 phiên thật, mỗi phiên bật, chạy qua khung giờ giao dịch rồi tắt.
- Thêm một lệnh đóng phiên (`session-end`) để mỗi tối kết thúc ở trạng thái không còn lệnh hay vị thế nào của bot.
- Dừng soak 72 h đang chạy. Giữ dữ liệu đã thu để ghi vào báo cáo.

## 2. Bối cảnh

### 2.1 Khung giờ quy đổi

Việt Nam không đổi giờ nên giờ Việt Nam được dùng làm mốc chính. Giờ server XM bằng giờ New York + 7 h, nên đổi giờ theo mùa.

| | Giờ Việt Nam | UTC | Giờ server (mùa đông, UTC+2) | Giờ server (mùa hè, UTC+3) |
|---|---|---|---|---|
| Bật hệ thống | 18:45 | 11:45 | 13:45 | 14:45 |
| Mở giao dịch | 19:00 | 12:00 | 14:00 | 15:00 |
| Ngừng vào lệnh mới | 22:45 | 15:45 | 17:45 | 18:45 |
| Đóng phiên, tắt | 23:00 | 16:00 | 18:00 | 19:00 |

- Khung giờ này nằm trọn trong phiên GOLD (server time thứ Hai 01:00 tới thứ Sáu 23:59). Nó không chạm giờ nghỉ hằng ngày 00:00–01:00 server.
- Thứ Bảy và Chủ nhật không có phiên.
- Ngày lễ: 25/12 và 01/01 thị trường đóng hoặc thanh khoản mỏng, nên không chọn làm phiên soak.

### 2.2 Soak 72 h còn kiểm tra gì

| Mục | Còn cần? |
|---|---|
| Rò bộ nhớ sau nhiều ngày chạy liền | Không: mỗi ngày tắt rồi bật lại |
| Qua đêm, giờ nghỉ hằng ngày, cuối tuần | Không: không giữ lệnh, không chạy lúc đó |
| Terminal rớt, AlgoTrading tắt, tick ngừng giữa phiên | Có, trong 4 h phiên |
| Bật đầu phiên: kết nối, đối soát, đo lệch giờ | Có, và cần hơn trước vì ngày nào cũng làm |
| Đóng cuối phiên: không còn lệnh treo hay vị thế | Có. Hiện chưa có test riêng |

Đã có từ soak 72 h (05:25–07:02 UTC ngày 2026-12-24): 98 mẫu, 0 lỗi, RAM khoảng 0,4 GiB.

## 3. Đề xuất

### 3.1 Lệnh đóng phiên `moonie session-end <account_ref>`

Chạy theo thứ tự sau:

1. Bật stop. Lệnh này đã có: chặn lệnh mới và hủy mọi pending của bot.
2. Đóng mọi vị thế của bot. Chỉ đóng lệnh có magic và comment `mn:` của bot, không đụng lệnh Host. Mỗi lần đóng đi qua Gateway như lệnh CLOSE thường (write-ahead, idempotency key).
3. Đối soát lại, rồi kiểm tra không còn pending hay vị thế nào của bot và không còn intent `UNKNOWN`.
4. Ghi sự kiện `SESSION_END` với kết quả `FLAT` hoặc `NOT_FLAT`, kèm lý do. Trả mã thoát khác 0 nếu chưa sạch.

Lần bật phiên sau, stop vẫn bật. Host hoặc runner tắt stop sau khi đối soát sạch.

Chưa làm trong v0.0: Gateway tự chặn lệnh ngoài khung giờ (lý do `OUTSIDE_SESSION`) và tự đóng phiên theo đồng hồ. Phần này thuộc v0.1, khi có chiến lược. Ở v0.0 runner gọi `session-end` đúng giờ.

### 3.2 T16 mới: soak theo phiên

`scripts/session_soak.py` chạy một phiên:

1. **18:45: bật.** Khởi động terminal, worker, Gateway trên Xvfb. Đối soát: `startup_locked` false, `time_offset` OK, AlgoTrading bật. Đo thời gian từ lúc bật tới khi sẵn sàng.
2. **19:00–23:00: theo dõi.** Mỗi phút ghi health, tuổi tick, Gateway (giống `soak.py`). Mỗi 5 phút ghi RAM và CPU.
3. **Một vòng lệnh mỗi phiên**, chọn theo phương án ở §4:
   - Phương án P (mặc định): một pending xa giá 0,01 lot, không khớp, không tốn margin. `session-end` hủy nó.
   - Phương án M: một lệnh market 0,01 lot có SL (rủi ro tối đa 3 USD). `session-end` đóng nó.
4. **23:00: đóng.** Chạy `session-end`, rồi tắt Gateway, worker, terminal. Ghi trạng thái cuối.

Điều kiện đạt, phải đúng cho cả 3 phiên:

- Bật tới sẵn sàng dưới 120 s. Đối soát sạch, lệch giờ OK.
- Trong phiên: tick không cũ quá 10 s quá 3 phút liền. Nếu rớt kết nối thì tự phục hồi dưới 60 s. Không có lỗi nào không giải thích được.
- `session-end` trả `FLAT`: 0 pending, 0 vị thế của bot, 0 intent `UNKNOWN`.
- RAM toàn bộ dưới 3 GiB.
- Lệnh Host (nếu có) không đổi.

Lịch đề xuất (chỉ ngày giao dịch, tránh 25/12): tối 24/12, 26/12 và 29/12. Nếu một phiên trượt thì chạy bù vào tối giao dịch kế tiếp. Gate v0.0 có thể đóng sớm nhất ngày 29/12.

### 3.3 Soak 72 h đang chạy

Dừng soak (`soak.pid`), watcher, worker, Gateway và container `moonie-xvfb` đang chạy, vì T16 mới tự bật và tắt chúng mỗi phiên. Giữ file `~/moonie-data/soak/20261224T052510Z.jsonl` và ghi vào báo cáo dưới tên "soak liên tục 1,6 h, 0 lỗi" làm bằng chứng phụ.

## 4. Cần Host chọn

| # | Câu hỏi | Phương án |
|---|---|---|
| 1 | Vòng lệnh mỗi phiên | **P (khuyến nghị):** pending xa giá, không rủi ro, không cần nâng giới hạn. **M:** market 0,01 lot có SL, test được cả lệnh đóng vị thế thật; cần nâng `max_market_opens` của `poc_lifecycle` từ 5 lên 8 (đã dùng 5/5), thêm rủi ro tối đa 3 × 3 USD |
| 2 | Số phiên | **3 (khuyến nghị)** hoặc 5 |
| 3 | Ai bật phiên | **Runner tự chạy theo giờ (khuyến nghị)**, hoặc Host gõ lệnh mỗi tối |

## 5. Thay đổi kèm theo nếu duyệt

- `docs/poc_v0_0_plan.md`: sửa dòng T16. Thêm quyết định #23 (khung giờ 19:00–23:00 giờ Việt Nam, không giữ lệnh qua đêm).
- Code: thêm `session-end` (Gateway, service, CLI), lý do `SESSION_END`, unit test với `mt5` giả. Phải qua ruff, mypy và pytest.
- `scripts/session_soak.py`, cập nhật `docs/poc_v0_0_setup.md` (cách chạy) và báo cáo (T16).
- Không đổi: kiến trúc, risk cap A (trừ khi chọn phương án M), Demo 2 chỉ đọc, Live tắt.
