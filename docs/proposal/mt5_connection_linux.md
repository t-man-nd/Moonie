# Proposal: Kết nối MT5 cho Gateway trên Linux, học từ Miledas

| | |
|---|---|
| **Trạng thái** | `APPROVED` (Host, 2026-12-11) |
| **Ngày** | 2026-12-11 |
| **Phạm vi** | v0.0: chỉ phần kết nối MT5 của gateway (`mt5_worker`) |
| **Liên quan** | `docs/poc_v0_0_plan.md` mục 2, T14; `docs/poc_v0_0_setup.md` |

---

## 1. Tóm tắt

- Lấy lại **cách kết nối MT5 của Miledas**: chỉ dùng gói chính thức `MetaTrader5`, không cài bridge hay ứng dụng ngoài.
- Chạy đúng cách đó trong **Windows Python dưới Wine** (đã cài: Python 3.12.10, `MetaTrader5` 5.0.6231, `numpy`).
- Bổ sung những gì Miledas thiếu: chỉ định terminal, kiểm tra đúng tài khoản, timeout, kết nối lại.
- Ưu tiên tốc độ: giữ **một phiên MT5 mở suốt**, và **đẩy giá** sang Linux qua kết nối mở sẵn thay vì để Linux hỏi liên tục.
- Chỉ học phần kết nối. **Không** lấy cách vận hành hệ thống của Miledas.

## 2. Bối cảnh

### 2.1 Miledas kết nối MT5 thế nào
Nguồn: `old_ver/Miledas/scripts/download_history.py`, file duy nhất của Miledas có code MT5 chạy được.

| Bước | Miledas làm | Đánh giá |
|---|---|---|
| Thư viện | `import MetaTrader5`, không gì khác | ✅ Giữ: ít phụ thuộc |
| Đăng nhập | `mt5.initialize(login, password, server)` từ `.env`; nếu thiếu thì gắn vào terminal đang mở | ✅ Giữ nhánh đăng nhập bằng `login, password, server` (bỏ `.env`, đọc từ `accounts/`) |
| Kiểm tra | In `account_info()` ra màn hình | ⚠️ Chỉ in, không so với tài khoản mong đợi |
| Chọn symbol | `symbol_select(symbol, True)` trước khi lấy dữ liệu | ✅ Giữ |
| Lấy dữ liệu | `copy_rates_from_pos(..., 0, n)` | ⚠️ Lấy cả nến chưa đóng |
| Lỗi | `last_error()` rồi thoát | ⚠️ Không có timeout, không kết nối lại |
| Kết thúc | `mt5.shutdown()` | ✅ Giữ |

### 2.2 Khác biệt khi lên Linux
- `MetaTrader5` chỉ chạy trong Windows Python, nên code kết nối nằm trong `mt5_worker` (Wine).
- Logic an toàn vẫn ở Gateway trên Linux như plan.
- Giữa worker và Linux có thêm một chặng mạng nội bộ; đây là chỗ cần làm nhanh.

## 3. Đề xuất

### 3.1 Khởi động kết nối (tự đăng nhập)
1. Worker đọc thông tin đăng nhập từ `accounts/<mode>.json` (Host chỉ định):
   - `accounts/demo.json`: 3 tài khoản XM Demo. **Demo 1** (phần tử đầu tiên) là tài khoản duy nhất dùng cho test POC.
   - `accounts/sandbox.json`: 1 tài khoản XM Demo dành cho nghiên cứu. Đối xử như Demo (mode `DEMO`, mọi quy tắc Demo), gắn nhãn `research`. Không dùng cho test POC.
   - Sandbox theo spec vẫn chỉ mô phỏng, không đăng nhập broker.
   - **`accounts/live.json`: không đọc, không mở**, đến khi Host cho phép bằng văn bản. Code chặn đường dẫn này theo cấu hình, có test.
2. Mỗi tài khoản (`id`, `server`, `mt_id`, `password`) chạy trong **một Wine prefix + một terminal riêng**.
3. Worker gọi `mt5.initialize(path=<terminal64.exe>, login=mt_id, password=..., server=..., timeout=<ms>)`.
4. So `account_info().login/server` với `mt_id/server` trong file.
   - Sai hoặc không đọc được: từ chối khởi động, ghi reason code.
5. `symbol_select` cho các symbol cần dùng, lấy tên chính xác từ `symbol_info`.

Bảo vệ secret:
- `accounts/` đã nằm trong `.gitignore`. Quyền file là `600` (đã đổi, kiểm tra 2026-12-20).
- Password chỉ giữ trong bộ nhớ worker; không ghi log, không trả qua API, không đưa vào message stream.
- Mất phiên: tự đăng nhập lại theo 3.2.

### 3.2 Giữ phiên và kết nối lại
- **Một phiên `initialize` suốt vòng đời worker**, không mở lại mỗi request.
- Kiểm tra sức khỏe định kỳ (`terminal_info().connected`, `account_info()`).
- Mất kết nối: thử lại có giới hạn, có backoff. Trong lúc mất kết nối, worker báo trạng thái `DISCONNECTED`, Gateway chặn lệnh mới.
- Trước mỗi lệnh ghi: kiểm tra lại login/server (như plan).

### 3.3 Đường dữ liệu nhanh
```
MT5 terminal ── worker (Wine) ──stream, 127.0.0.1 + token──▶ Linux (tín hiệu)
                     ▲
                     └──HTTP── Gateway (lệnh, như plan)
```
- **Kênh giá (Host duyệt 2026-12-11; hoãn 2026-12-24, xem mục 7.4):** worker đọc `symbol_info_tick` theo vòng ngắn, chỉ cho symbol đang dùng, và đẩy ngay qua kết nối mở sẵn.
- **Sự kiện đóng nến:** phát hiện bằng tick đầu của nến mới, xác nhận bằng `copy_rates_from_pos(..., 1, n)` (chỉ nến đã đóng).
- **Mỗi message** có `seq`, `time_msc` của broker và `sent_at`, để đo trễ và phát hiện mất gói. Mất gói thì lấy lại nến qua HTTP.
- **Kênh lệnh:** giữ nguyên HTTP qua Gateway; không đổi quyền.
- Worker chỉ dùng thư viện chuẩn của Python; không thêm gói.

### 3.4 Không làm
- Không dùng bridge bên thứ ba (mt5linux, rpyc...).
- Không viết EA MQL5 lúc này. Chỉ xét nếu số đo ở mục 5 cho thấy vòng đọc tick trong Wine là chỗ chậm.

## 4. Thay đổi so với plan v0.0

| Mục plan | Thay đổi |
|---|---|
| 2. Kiến trúc | Thêm kênh stream worker → Linux cho giá |
| 2.1 Worker | Thêm 3.1, 3.2 (khởi động, kiểm tra tài khoản, kết nối lại) |
| 4. Secret | Đọc từ `accounts/demo.json`, `accounts/sandbox.json` thay cho `~/.config/moonie/secrets/`; quyền `600`; `live.json` bị chặn |
| T14 | Đo theo mục 5 |

## 5. Kiểm chứng

| Kiểm tra | Cách làm | Đạt khi |
|---|---|---|
| Kết nối | `initialize(path)` trên XM Demo | `account_info()` khớp cấu hình |
| Sai tài khoản | Đổi `mt_id` trong cấu hình test | Worker từ chối, có reason code |
| Chặn Live | Cấu hình trỏ tới `live.json` | Worker không mở file, từ chối khởi động |
| Mất kết nối | Ngắt mạng, tắt terminal | Báo `DISCONNECTED`, kết nối lại được, không gửi lệnh trong lúc mất |
| Trễ giá | Đo p50/p95/p99: broker → worker → Linux | `TBD/POC`: Host chốt ngưỡng sau số đo đầu |
| So sánh | Linux hỏi qua HTTP vs worker đẩy | Chọn cách nhanh hơn theo số đo |
| CPU | Vòng đọc tick với 1 và 2 terminal | `TBD/POC` |

Chưa có số đo nào; mọi lợi ích về tốc độ ở trên là giả định.

## 6. Rủi ro

- Vòng đọc tick quá ngắn tốn CPU → chỉnh chu kỳ theo số đo.
- Gói `MetaTrader5` có thể lỗi dưới Wine ở một số hàm → POC kiểm từng hàm dùng tới, ghi vào `poc_v0_0_setup.md`.
- Terminal tự cập nhật có thể làm hỏng kết nối → ghi build, theo dõi sau mỗi lần cập nhật.

## 7. Cần Host quyết

1. ~~Đưa kênh stream (3.3) vào v0.0 hay để v0.1.~~ **Đã quyết (2026-12-11): làm trong v0.0.**
2. ~~Worker có giữ password không.~~ **Đã quyết (2026-12-11): tự đăng nhập từ `demo.json`, `sandbox.json`; không động vào `live.json` khi chưa được phép.**
3. ~~Vai trò tài khoản trong `sandbox.json`.~~ **Đã quyết (2026-12-11): là tài khoản XM Demo dành cho nghiên cứu, áp mọi quy tắc Demo. Mọi test POC chỉ chạy trên Demo 1.**
4. **Thay đổi (2026-12-24):** hoãn kênh đẩy giá (3.3). v0.0 lấy giá qua HTTP sẵn có, đo trong T14/T15; chỉ làm kênh đẩy khi số đo không đạt ngưỡng Host chốt. Nguồn: `docs/proposal/poc_v0_0_review_fixes.md` B10.
