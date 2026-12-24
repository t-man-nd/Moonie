# Proposal: So sánh kiến trúc v0.0 với Miledas (old_ver)

| | |
|---|---|
| **Trạng thái** | `APPROVED` (Host, 2026-12-24) |
| **Ngày** | 2026-12-24 |
| **Phạm vi** | v0.0: `docs/poc_v0_0_plan.md` §2.3, §5, §6 |
| **Liên quan** | `old_ver/Miledas/` (README, `config.yaml`, `shared/config_schema.py`, `shared/constants.py`, `scripts/download_history.py`, `.github/workflows/test.yml`), `docs/v0.0.txt` dòng 72–73, `docs/idea_v2.txt` §11 |

---

## 1. Tóm tắt

- Miledas chủ yếu là thiết kế trên giấy. Toàn bộ phần live (`src/main.py`, `src/core/*`, `src/data/*`, `src/bot/telegram_bot.py`) và 3 file test (`test_mt5_bridge`, `test_risk_manager`, `test_backtester`) đều **rỗng**. Code chạy được: schema config, features, metrics, môi trường RL, script tải dữ liệu.
- Về execution, kiến trúc Moonie v0.0 **phủ hết và chặt hơn** Miledas. Không cần đổi kiến trúc.
- Còn 2 chỗ nên thêm vào plan (C1 do brief đã yêu cầu, C2 là lớp phòng thủ rẻ học từ Miledas), cộng 1 việc phụ (C3).

## 2. So sánh

| Chủ đề | Miledas | Moonie v0.0 | Kết luận |
|---|---|---|---|
| Nơi chạy | Windows, chung process | Linux Gateway + Wine worker | Moonie |
| Kết nối MT5 | `initialize(login, password, server)` từ `.env`; không chỉ định terminal | `initialize(path, …)`, mỗi tài khoản một prefix | Moonie (đã học phần tốt) |
| Kiểm tra đúng tài khoản | Chỉ in ra màn hình | So login/server lúc khởi động và trước mỗi lệnh ghi | Moonie |
| Phân biệt Demo/Live | Một cờ `use_sandbox` | Mode theo tài khoản, LIVE bị schema chặn, `live.json` không mở | Moonie |
| Schema config | Pydantic, có chốt chặn khi Live | Pydantic, chặn từ lúc nạp | Tương đương; giữ cách làm |
| Magic | Cố định theo **cặp tiền** (2601…) | Cố định theo **tài khoản** + một lệnh bot mỗi symbol | Moonie (phân biệt được nhiều tài khoản) |
| Chống gửi trùng / timeout | Không có | Idempotency key, write-ahead, UNKNOWN → reconcile | Moonie |
| Lưu trạng thái chống crash | JSON (`state_store`, chưa viết) | SQLite WAL, transaction | Moonie |
| Stop khẩn cấp | Telegram `/stop`, kill-switch **đóng hết vị thế** | CLI `stop`; giữ SL, không đóng vị thế, không đụng lệnh Host; giữ qua restart | Moonie theo brief |
| **Trần lỗ ngày** | `max_drawdown_daily_pct` → kill-switch | Plan nhắc "bộ đếm risk" nhưng **chưa có bước kiểm tra** | **Thiếu → C1** |
| **Trần lot mỗi lệnh** | `max_lot_size_per_trade` | Chỉ tính lot theo % risk, không có trần cứng | **Thiếu → C2** |
| Lọc spread | Theo ATR (chỉ mô tả) | `max_spread_points` kiểm tra ngay lúc gửi | Moonie đủ cho v0.0 |
| Giờ | `timezone: UTC` khai báo nhưng không dùng; ghi giờ server như UTC | Đổi giờ server → UTC, so offset, NTP | Moonie |
| Nến | `copy_rates_from_pos(…, 0, n)` lấy cả nến chưa đóng | Chỉ nến đã đóng | Moonie |
| Symbol | Ghi `GAUUSD` (không có trên XM) | Lấy tên chính xác qua `symbol_info` (T11) | Moonie |
| Secret | `.env` trong thư mục dự án | `accounts/*.json` quyền 600, redact log | Moonie |
| CI | GitHub Actions chạy pytest | Chưa có | **Nên có → C3** |
| Rollback model, Telegram, RL | Có thiết kế | Ngoài phạm vi v0.0 | Xem lại ở v0.2+ |

## 3. Đề xuất

### C1. Bộ đếm risk theo profile vào chuỗi kiểm tra (brief v0.0 dòng 72)
- Brief yêu cầu profile Demo có "trần lỗ ngày/tuần, tổng rủi ro mở và số vị thế". idea_v2 §11, profile Demo 1%: lỗ ngày 3%, tuần 6%, rủi ro mở 3%, tối đa 3 vị thế.
- Thêm vào chuỗi kiểm tra (§2.3, sau "Risk: lot · margin · stop · R:R"): vượt trần → chặn, reason `DAILY_LOSS_LIMIT`, `WEEKLY_LOSS_LIMIT`, `OPEN_RISK_LIMIT`, `MAX_POSITIONS`.
- Khác Miledas: **không tự đóng vị thế**, chỉ chặn lệnh mới (giữ SL đã đặt). Ngày/tuần tính theo UTC (§2.6).
- Bộ đếm lưu SQLite, giữ qua restart (T09 đã kiểm tra phần giữ).
- Test: thêm vào T04 (unit) các trường hợp vượt từng trần.

### C2. Trần lot cứng mỗi lệnh
- Thêm `max_lot_per_order` vào config của từng tài khoản. Schema bắt buộc có giá trị. Đề xuất cho Demo trong v0.0: **0.01**.
- Kiểm tra ở Gateway **và** ở worker (lớp hai, giống kiểm tra magic). Vượt → `LOT_ABOVE_CAP`.
- Lý do: nếu lỗi tính lot (sai đơn vị, sai contract size) thì vẫn không thể gửi lệnh lớn.
- Test: thêm vào T04 (unit) và kiểm tra worker từ chối khi Gateway bị bỏ qua.

### C3. CI chạy pytest
- Khi bắt đầu có code (bước 2 của plan): thêm `.github/workflows/test.yml` chạy `ruff` + `pytest` (chỉ unit test, không cần MT5) cho mỗi push/PR.
- Không đưa secret vào CI.

## 4. Thay đổi so với plan

| Mục plan | Thay đổi |
|---|---|
| §2.3 | C1: thêm bước bộ đếm risk; C2: trần lot |
| §2.5 | C2: worker kiểm tra trần lot lần hai |
| §4 | C2: `max_lot_per_order` trong `accounts.yaml` |
| §6 | T04 thêm các trường hợp C1, C2 |
| §7 bước 2 | C3: thêm CI |
| `docs/structure/02`, `03` | Vẽ thêm bước C1, C2 |

## 5. Quyết định của Host (2026-12-24)

1. **C1:** Đồng ý số của idea_v2 profile Demo 1%: lỗ ngày 3%, tuần 6%, rủi ro mở 3%, tối đa 3 vị thế.
2. **C2:** Đồng ý trần 0.01 lot cho Demo trong v0.0.
3. **C3:** Đồng ý thêm CI GitHub Actions ở bước 2.
