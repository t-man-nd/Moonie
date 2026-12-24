# Proposal: Cải thiện plan POC v0.0 sau rà soát

| | |
|---|---|
| **Trạng thái** | `APPROVED` (Host, 2026-12-24) |
| **Ngày** | 2026-12-23 |
| **Phạm vi** | v0.0: `docs/poc_v0_0_plan.md`, `docs/proposal/mt5_connection_linux.md`, `requirements.txt`, `.gitignore` |
| **Liên quan** | `docs/v0.0.txt`, `docs/idea_v2.txt` (mục 8, 11, 13, 18, 20), `docs/AGENTS.md`, `old_ver/Miledas/scripts/download_history.py` |

---

## 1. Tóm tắt

- Rà soát `poc_v0_0_plan.md` với brief, spec và trạng thái máy ngày 2026-12-20. Plan đúng hướng; không đổi kiến trúc.
- **Phần A:** cập nhật thông tin đã cũ (Python, Wine, `.gitignore`, quyền file) và thêm nhật ký quyết định.
- **Phần B:** bổ sung các chỗ còn thiếu, gồm giờ server MT5, quy tắc một vị thế cho mỗi symbol, đo margin, kiểm tra giá cũ ngay lúc gửi lệnh, quyền sở hữu lệnh và chạy song song.
- **Host duyệt toàn bộ (2026-12-24):** A1–A5, B1–B5, B7–B9, B11. B9 kèm giới hạn sửa lệnh 3 lần/ticket, cách nhau ≥ 60 s.
- **Hoãn:** chạy terminal không màn hình (B6), kênh đẩy giá (B10, Host đồng ý hoãn 2026-12-24).
- **Không làm:** chiến lược, Web UI, AI, Live.

## 2. Bối cảnh

### 2.1 Chỗ plan đã cũ (đo ngày 2026-12-20)

| Mục plan | Plan ghi | Thực tế |
|---|---|---|
| §0, §3 Python | 3.12 qua `uv` | `.venv` là 3.10.12 và chưa có gói; `uv` 0.13.14 đã cài; Python 3.12.16 đã cài qua `uv` |
| `requirements.txt` | Đích là Python 3.10 | Mâu thuẫn với plan |
| §3 Wine | "cần sudo", "3.11 hoặc 3.12" | Đã cài Wine 11.0 và Windows Python 3.12.10 (`poc_v0_0_setup.md`) |
| §4 `.gitignore` | "còn dòng PowerShell" | Đã sửa; còn thiếu `configs/accounts.yaml`, `*.env`, `moonie-data/` |
| Proposal MT5 §3.1 | `accounts/` đang có quyền `664` | Đã là `600` |
| §9 | Chưa ghi quyết định nào của Host | Đã có quyết định ở proposal MT5 (2026-12-11) |

### 2.2 Python nào chạy được `requirements.txt`

Đã thử giải phụ thuộc (resolve) bằng `uv pip compile` cho Linux x86_64. Mới resolve, **chưa cài và import thử**.

| Python | Kết quả | numpy | torch (CPU) | scipy | scikit-learn |
|---|---|---|---|---|---|
| 3.10 | OK, nhưng kẹt ở bản cũ | 2.2.6 | 2.14.1 | 1.15.3 | 1.7.2 |
| 3.11 | OK | 2.4.6 | 2.16.0 | 1.17.1 | 1.9.1 |
| **3.12** | OK | **2.5.5** | 2.16.0 | 1.18.1 | 1.10.0 |
| 3.13 / 3.14 | OK | 2.5.5 | 2.16.0 | 1.18.1 | 1.10.0 |

- Python 3.10 đã hết hỗ trợ (EOL 10/2026), và các thư viện ML đã ngừng phát hành bản mới cho 3.10.
- 3.12 có cùng phiên bản minor với Windows Python trong Wine (3.12.10), và cùng `numpy` 2.5.5. Dữ liệu trao đổi giữa hai bên ít rủi ro lệch hơn.
- `pyarrow<22` đang giữ ở 21.0.0 với mọi bản Python. Chưa cần đổi.

### 2.3 Bản cũ Miledas xử lý giờ và giá cũ như thế nào

Nguồn: `old_ver/Miledas/`. Các file `src/main.py`, `src/core/risk_manager.py`, `src/data/mt5_bridge.py` đều **rỗng (0 dòng)**. Code MT5 duy nhất là `scripts/download_history.py`.

| Việc | Miledas làm | Hệ quả |
|---|---|---|
| Giờ nến | `pd.to_datetime(time, unit='s')`, không chuyển múi giờ | Giờ server XM bị ghi như thể là UTC, lệch 2–3 giờ |
| So thời gian | Dùng `datetime.now()` theo giờ máy | Trộn giờ máy với giờ server |
| `timezone: "UTC"` trong `config.yaml` | Khai báo nhưng không code nào dùng | Chỉ có trên giấy |
| Kiểm tra giá cũ | Không có | Không có gì để tái sử dụng |

→ Moonie phải tự làm phần giờ (B1) và phần kiểm tra giá cũ (B5).

## 3. Đề xuất

### 3.1 Phần A: cập nhật plan

| ID | Việc | Trạng thái |
|---|---|---|
| A1 | Chốt **Python 3.12** qua `uv` cho Linux. Tạo lại `.venv`, cài tập gói v0.0, ghi `requirements.lock`. Sửa đầu `requirements.txt` từ "Python 3.10" thành "3.12". | Xong (2026-12-24): `.venv` 3.12.16, import thử toàn bộ gói đạt, đã có `requirements.lock` |
| A2 | §3: ghi Wine 11.0 và Windows Python 3.12.10 là "đã cài", bỏ chữ "cần sudo". | Host đã chấp nhận |
| A3 | `.gitignore`: thêm `*.env`, `configs/accounts.yaml`, `moonie-data/`. Sửa câu tương ứng ở §4. | Host đã chấp nhận |
| A4 | Proposal MT5 §3.1: ghi quyền là `600` (đã đổi). | Host đã chấp nhận |
| A5 | Thêm nhật ký quyết định vào §9 (xem dưới) và sắp lại thứ tự T16/T17. | Host đã chấp nhận (2026-12-24) |

**A5. Nhật ký quyết định ở §9**

| # | Câu hỏi | Quyết định | Ngày | Ảnh hưởng tới |
|---|---|---|---|---|
| 1 | … | … / `CHỜ` | … | §… |

- Mỗi khi Host quyết một việc, agent cập nhật dòng tương ứng. Không xóa dòng cũ; nếu quyết định thay đổi thì ghi dòng mới.
- Ghi lại các quyết định đã có: kênh đẩy giá, tự đăng nhập, vai trò `sandbox.json` (2026-12-11).
- Plan đổi trạng thái thành `APPROVED` khi Host duyệt kiến trúc §2.
- T16/T17: **chỉ đổi thứ tự dòng**, giữ nguyên số ID vì các tài liệu khác đã tham chiếu.

### 3.2 B1. Giờ server MT5 → UTC (cách nhanh, ít phức tạp nhất)

**Vấn đề:** MT5 trả về `time` theo giờ server XM, dưới dạng epoch. Plan ghi `open_time_utc` nhưng không nói cách chuyển đổi (idea_v2 §8, §13 yêu cầu xử lý DST).

**Cách làm:**
- Giờ server kiểu "GMT+2 mùa đông, GMT+3 mùa hè, đổi giờ theo lịch Mỹ" luôn bằng **giờ New York + 7 giờ**. Hàm chuyển đổi chỉ cần một dòng với `zoneinfo`:
  `utc = (server_naive − 7h) gán múi America/New_York → đổi sang UTC`.
  Không cần tự duy trì bảng ngày đổi giờ.
- XM có dùng đúng quy ước này hay không là `TBD/POC`. Kiểm chứng như sau:
  - Mỗi khi worker khởi động hoặc kết nối lại, và thị trường đang mở: so `tick.time_msc` mới nhất với giờ UTC của máy, làm tròn ra giờ chẵn → offset đo được.
  - Offset đo được phải bằng offset tính theo công thức. Nếu lệch → dừng ghi dữ liệu, reason `TIME_OFFSET_MISMATCH`.
- Lưu cả `server_time` gốc và `time_utc` để có thể tính lại khi cần.
- Health: kiểm tra `timedatectl` báo đồng bộ NTP (idea_v2 §20 "Time sync monitor"). Nếu không đồng bộ → `CLOCK_UNSYNCED`, chặn lệnh mới.
- Giờ đổi của ngày đổi giờ rơi vào sáng Chủ nhật theo giờ New York. Lúc đó thị trường GOLD đóng cửa, nên không có giờ nhập nhằng.

- **Hiển thị (Host yêu cầu 2026-12-24):** dữ liệu và log lưu bằng UTC; khi hiển thị cho Host (log đọc, báo cáo, sau này là UI) thì đổi sang **giờ Việt Nam** (`Asia/Ho_Chi_Minh`, UTC+7, không đổi giờ). Giờ server không ảnh hưởng tới việc vào lệnh: lệnh khớp theo giá, giờ chỉ dùng để ghi nhận.

**Test:** 3 unit test (một ngày mùa đông, một ngày mùa hè, tuần đổi giờ) + 1 test hiển thị UTC → giờ VN. Trên Demo: ghi offset đo được vào báo cáo.

### 3.3 B2. Một vị thế mỗi symbol/account (Host đã chấp nhận)

- Ghi quy tắc của idea_v2 §11 vào plan: mỗi account chỉ có **một vị thế hoặc lệnh pending của bot cho mỗi symbol**.
- Pre-check ở Gateway: nếu đã có lệnh hoặc vị thế của bot trên symbol đó (tính cả intent đang `SUBMITTING`/`UNKNOWN`) → chặn, reason `DUPLICATE_EXPOSURE`.
- Đối soát cũng nhờ quy tắc này: mỗi symbol chỉ có một lệnh của bot, nên khi XM không giữ `comment` vẫn khớp đúng lệnh.
- Thêm test **T19** (unit + Demo): đã có một pending → yêu cầu mở lệnh thứ hai bị chặn, không có request nào đi ra MT5.

### 3.4 B3. Đo margin trước khi chọn A/B/C ở §5

**Giải thích ngắn:** muốn mở lệnh, broker giữ lại một khoản tiền làm ký quỹ (margin).
Margin ≈ `contract_size × lot × giá ÷ leverage`.
Ví dụ (số giả định, chưa đo): 0.01 lot GOLD = 1 oz. Giá 4.000 USD/oz, leverage 1:100 → margin ≈ 40 USD, tức **40% của tài khoản 100 USD**.

Hệ quả:
- Tài khoản 100 USD chỉ đủ khoảng 1 vị thế GOLD mỗi lúc.
- Trong test chống gửi trùng, lệnh trùng (nếu có lỗi) có thể bị broker từ chối vì thiếu margin. Khi đó ta tưởng không có lỗi, trong khi lỗi vẫn còn.

**Cách làm:**
- Thêm vào T11 một bước **chỉ đọc**: `symbol_info` GOLD, `order_calc_margin` cho 0.01 lot mua/bán, `order_calc_profit` cho vài khoảng SL, `order_check` cho một lệnh mẫu. Ghi số thật vào §5. Host chọn A/B/C **sau** bước này.
- Test chống trùng (T05–T07) dùng **lệnh pending đặt xa giá**. Pending không chiếm margin, nên lệnh trùng (nếu có) sẽ hiện ra rõ ràng.
- Plan bổ sung `order_check` trước khi gửi lệnh (idea_v2 §11).

### 3.5 B4. Chạy song song: một luồng MT5 cho mỗi terminal, nhiều terminal chạy cùng lúc

**Giải thích ngắn:**
- Mỗi terminal MT5 chỉ có **một kết nối** tới gói `MetaTrader5`. Nếu hai việc (ví dụ đọc giá và gửi lệnh) cùng gọi vào một lúc, kết quả có thể lẫn lộn.
- Cách an toàn: trong mỗi worker, chỉ **một luồng** được gọi MT5. Các việc khác xếp hàng, **lệnh ghi được ưu tiên** trước việc đọc. Hàng đợi có giới hạn; đầy thì trả `WORKER_BUSY`.
- Điều này **không** làm toàn hệ thống chạy nối tiếp. Mỗi tài khoản có terminal và worker riêng, nên **các tài khoản vẫn chạy song song**. Training cũng chạy ở process riêng, không đi qua MT5.

**Docker có an toàn hơn không:**

| Tiêu chí | Native (plan hiện tại) | Mỗi tài khoản một container |
|---|---|---|
| Cô lập secret | Quyền file `600` | Mỗi container chỉ mount secret của mình; `live.json` không bao giờ được mount |
| Chặn training gửi lệnh | Dựa vào code/token | Container training **không có đường mạng tới Gateway** |
| Giới hạn CPU/RAM | Phải tự làm (`nice`, systemd) | `--cpus`, `--memory` theo từng container |
| Khởi động lại khi lỗi | systemd | `restart: unless-stopped` |
| Chạy không màn hình | Cần cài Xvfb (B6) | Xvfb nằm sẵn trong image |
| Độ phức tạp ở v0.0 | Thấp | Cao hơn; Wine trong container chưa được kiểm chứng |

**Đề xuất:**
- v0.0: chứng minh Wine chạy được **native trước**, ít biến số nhất, đúng brief.
- Thêm **T20** (sau T15): chạy cùng worker và terminal Demo 1 trong một container (Docker 29.10.2 đã có). So CPU/RAM, độ trễ và khả năng kết nối lại với bản native. Chỉ đo, không gửi lệnh.
- Nếu T20 đạt: từ v0.1 dùng mô hình sau.

```
 docker network "exec" (internal)          docker network "train" (không tới gateway)
┌────────────┐  ┌────────────┐            ┌─────────────────────────┐
│ mt5-demo1  │  │ mt5-demo2  │ ...        │ trainer (RL/ML)         │
│ wine+xvfb  │  │ wine+xvfb  │            │ --cpus=N --memory=M     │
│ + worker   │  │ + worker   │            │ chỉ đọc dữ liệu Parquet │
└─────▲──────┘  └─────▲──────┘            └─────────────────────────┘
      └──────┬────────┘
       ┌─────┴─────┐
       │  gateway  │  bind 127.0.0.1 + token
       └───────────┘
```

- Chia tài nguyên (`TBD/POC`, chốt theo T15/T20): ưu tiên CPU cho execution, training lấy phần còn lại và bị tạm dừng trước khi ảnh hưởng tới execution (idea_v2 §9).

### 3.6 B5. Kiểm tra giá cũ ngay lúc gửi lệnh (Host đã chấp nhận)

- **Có cần không:** có. Brief 4.4 và AGENTS.md bắt buộc chặn lệnh mới khi dữ liệu giá đã cũ. Miledas không có phần này (mục 2.3).
- **Cách làm (ưu tiên chính xác và nhanh):**
  - Gateway gửi kèm request `max_quote_age_ms`, `max_spread_points` và `deviation`.
  - Worker làm liền một mạch trong cùng một bước: kiểm tra login/server → `symbol_info_tick` → nếu vượt ngưỡng thì từ chối (`QUOTE_STALE`, `SPREAD_TOO_WIDE`) → nếu không thì `order_send` với đúng giá vừa đọc.
  - Giá được kiểm tra chính là giá dùng để gửi lệnh. Chi phí chỉ thêm một lần gọi `symbol_info_tick`; đo trong T14.
  - Tuổi giá được tính bằng giờ UTC đã chuyển đổi theo B1.
  - Phân biệt "thị trường đóng cửa" (dựa vào phiên giao dịch trong snapshot) với "giá cũ".
  - Lệnh hủy pending bỏ qua kiểm tra này (brief 4.4).

### 3.7 B6. Chạy terminal không màn hình (hoãn)

- Ghi `TBD` trong plan: cần quyết trước soak test 72h (T16) và T10.
- Nếu Host chọn Docker (B4) thì mục này được giải quyết trong image.

### 3.8 B7. Nút AlgoTrading của terminal

- **Là gì:** nút "Algo Trading" trên thanh công cụ MT5. Khi nút tắt, terminal từ chối **lệnh do chương trình gửi**: `order_send` trả về retcode 10027. Chưa kiểm chứng trên máy này, vì terminal chưa được cài.
- **Không ảnh hưởng tới:** đọc giá, tải lịch sử, training ML/RL (dùng dữ liệu đã lưu và simulator), cũng như luồng signal để Host tự vào lệnh bằng tay.
- **Có ảnh hưởng tới:** bot gửi lệnh trên Demo, tức test vòng đời lệnh của v0.0 (T03–T10, T18, T19) và Demo Arena ở v0.4.
- **Cách làm:**
  - Host bật nút một lần trên GUI.
  - Mỗi lần khởi động, worker kiểm tra `terminal_info().trade_allowed` và `account_info().trade_expert`. Nếu false → chỉ cho đọc, reason `TERMINAL_TRADE_DISABLED`, health báo rõ.
- Đi kèm: cài terminal ở chế độ portable, mỗi tài khoản một thư mục riêng. Ghi `terminal_info().build` mỗi lần khởi động. Build đổi (do terminal tự cập nhật) → chỉ cho đọc, cho tới khi Host xác nhận sau smoke test T01 và T11.

### 3.9 B8. Định dạng `comment` và `magic` (Host đã chấp nhận)

- `magic`: mỗi `account_ref` có một giá trị cố định, khác 0, khai báo trong `accounts.yaml`. Schema kiểm tra giá trị là duy nhất. Lệnh Host tự đặt có magic = 0.
- `comment`: `mn:` + 12 ký tự đầu của `intent_id` (ULID, base32), tổng ≤ 16 ký tự, dưới giới hạn khoảng 31 ký tự của MT5. Bảng ánh xạ đầy đủ lưu trong SQLite.
- Thêm **T11b** (Demo): đặt pending xa giá có comment, đọc lại comment qua `orders_get`/`history_orders_get` và sau khi hủy. Ghi XM có giữ nguyên comment hay không.

### 3.10 B9. Kiểm tra quyền sở hữu lệnh

**Giải thích ngắn:** trên cùng một tài khoản Demo, Host có thể tự đặt lệnh (trên điện thoại hoặc terminal) và bot cũng đặt lệnh. Bot chỉ được động vào **lệnh của chính nó**. Cách phân biệt là `magic`: lệnh bot gửi mang magic của bot, còn lệnh tay có magic = 0.

- **Quy tắc:** một ticket thuộc bot khi và chỉ khi `magic` đúng của account đó **và** có intent tương ứng trong SQLite. Ngược lại → chặn, reason `NOT_OWNER`, không có request nào ra MT5. Lệnh của Host chỉ được đọc để tính exposure (idea_v2 §18).
- **Lớp thứ hai ở worker:** trước khi sửa/hủy/đóng, worker đọc lại ticket và so `magic` với giá trị trong request.
- Thêm **T18** (unit + Demo 1): Host tự đặt một pending xa giá. Bot thử sửa, hủy, đóng lệnh đó → bị chặn; lệnh của Host không đổi.
- T08 hiện chỉ kiểm tra việc này trong kịch bản stop; T18 phủ mọi trường hợp.
- **Giới hạn số lần sửa (Host yêu cầu 2026-12-24):** Gateway đếm số lần sửa (SL/TP/giá pending) trên mỗi ticket của bot.
  - Host chốt (2026-12-24): tối đa **3 lần sửa mỗi ticket trong cả vòng đời**, cách nhau tối thiểu **60 s**. Vượt → chặn, reason `MODIFY_LIMIT`, không có request nào ra MT5.
  - Ngưỡng khai báo trong config, schema kiểm tra. Bộ đếm lưu trong SQLite để không bị reset khi khởi động lại.
  - Lệnh hủy và đóng **không** bị giới hạn (là thao tác giảm rủi ro).
  - Lý do: sửa lệnh liên tục làm tăng tải lên broker, có thể bị broker đánh dấu, và thường là dấu hiệu bot bị lỗi vòng lặp.
  - Test bổ sung vào T18: sửa lần thứ 4, hoặc sửa lần 2 trong vòng 60 s → `MODIFY_LIMIT`.

### 3.11 B10. Kênh đẩy giá: đo trước, làm sau

**Giải thích ngắn:** đây **không phải web**. Đây là đường truyền nội bộ trong cùng một máy: worker (trong Wine) chủ động gửi giá mới sang chương trình Linux, thay vì Linux phải hỏi liên tục. Host đã duyệt làm trong v0.0 (proposal MT5, 2026-12-11).

**Đề xuất đổi thứ tự:**
- v0.0 dùng cách đơn giản trước: Linux hỏi giá qua HTTP sẵn có. Đo độ trễ và CPU trong T14/T15.
- Chỉ làm kênh đẩy nếu số đo cho thấy cách hỏi không đạt ngưỡng do Host chốt.
- Nếu phải làm: dùng `GET /stream` trên cổng HTTP sẵn có của worker, trả từng dòng JSON, dùng chung token. Mỗi message có `seq`, heartbeat mỗi 1 s, hàng đợi có giới hạn, khi tràn thì gửi message `gap` để Linux lấy bù dữ liệu.
- Việc này thay đổi một quyết định đã duyệt. **Host đã đồng ý hoãn (2026-12-24)**; ghi vào nhật ký quyết định §9.

### 3.12 B11. Kiểm tra cô lập tài khoản bằng Demo 2 chỉ đọc

- **Mục đích:** xác nhận việc cô lập làm được trên broker thật. **Không giao dịch** trên Demo 2.
- Demo 2 chạy trong prefix và terminal riêng, `execution_enabled=false` do schema áp. Gateway không có quyền ghi vào Demo 2.
- **Test 1:** worker cấu hình cho Demo 1 nhưng trỏ vào terminal của Demo 2 → từ chối khởi động (`ACCOUNT_MISMATCH`).
- **Test 2:** chạy hai worker cùng lúc, gửi lệnh test qua Gateway của Demo 1. Snapshot orders/positions của Demo 2 trước và sau phải giống hệt nhau.
- Kết quả dùng luôn cho T15 (tài nguyên của terminal thứ 2).

### 3.13 Không làm

- Không đổi kiến trúc Gateway (Linux) + worker (Wine).
- Không dùng Docker cho execution trong v0.0. Chỉ đo thử ở T20.
- Không làm kênh đẩy giá trước khi có số đo (nếu Host duyệt B10).
- Không gửi lệnh trên Demo 2, sandbox hay Live. Không mở `live.json`.
- Không sửa plan hay code trước khi proposal này được duyệt.

## 4. Thay đổi so với plan

| Mục plan | Thay đổi |
|---|---|
| §0, §3 | A1: Python 3.12 qua `uv`; A2: Wine và Windows Python "đã cài" |
| §2.1b | B10: kênh đẩy giá chỉ làm khi số đo yêu cầu |
| §2.3 | B2: quy tắc một vị thế mỗi symbol; B8: định dạng `comment`/`magic`; B9: quy tắc sở hữu |
| §2.4 | B4: thêm T20 đo worker chạy trong container; mô hình container cho v0.1 |
| §2 (mục mới 2.5) | B4: một luồng MT5 cho mỗi worker + hàng đợi ưu tiên; B5: kiểm tra giá liền một mạch trong worker |
| §2 (mục mới 2.6) | B1: chuyển giờ server → UTC, kiểm tra NTP |
| §3 / setup | B7: chế độ portable, AlgoTrading, theo dõi build; B6 ghi `TBD` |
| §4 | A3: `.gitignore`; B8: `magic` trong `accounts.yaml`; B11: Demo 2 `execution_enabled=false` |
| §5 | B3: đo margin, `order_check` trước khi Host chọn A/B/C |
| §6 | Thêm T11b, T18, T19, T20; T05–T07 dùng pending; T16/T17 đổi thứ tự dòng |
| §9 | A5: nhật ký quyết định |
| `requirements.txt` | A1: đích Python 3.12; thêm `requirements.lock` sau khi cài thử |
| Proposal MT5 | A4: quyền `600`; B10: ghi chú thứ tự làm kênh đẩy giá |

## 5. Kiểm chứng

| Kiểm tra | Cách làm | Đạt khi |
|---|---|---|
| A1 Python 3.12 | Tạo `.venv` 3.12 bằng `uv`, cài tập gói v0.0, import từng gói, chạy `pytest` rỗng | Cài và import không lỗi; có `requirements.lock` |
| B1 chuyển giờ | 3 unit test (mùa đông, mùa hè, tuần đổi giờ) | Offset bằng +2/+3 đúng ngày |
| B1 trên Demo | So offset đo được với offset tính theo công thức | Bằng nhau; nếu lệch → `TIME_OFFSET_MISMATCH` |
| B2 / T19 | Gửi lệnh thứ hai cùng symbol | Bị chặn, 0 request ra MT5 |
| B3 margin | Bước chỉ đọc trong T11 | Có số margin/profit/check thật trong §5 |
| B4 một luồng | Dùng `mt5` giả, assert mọi lời gọi cùng một thread id; stress test HTTP song song | Không có lời gọi từ luồng khác; lệnh ghi không bị chặn sau việc đọc |
| B4 / T20 | Worker và terminal Demo 1 chạy trong container | `TBD/POC`: so với native, ngưỡng chốt sau T15 |
| B5 | Unit test với tick cũ / spread rộng; Demo: đo thêm thời gian `symbol_info_tick` | Bị chặn đúng reason; lệnh hủy vẫn gửi được |
| B7 | Tắt AlgoTrading, khởi động worker | Health báo `TERMINAL_TRADE_DISABLED`, không gửi được lệnh |
| B8 / T11b | Pending kèm comment trên Demo 1 | Ghi rõ XM giữ hay đổi comment |
| B9 / T18 | Pending do Host tự đặt; bot thử sửa/hủy/đóng | Bị chặn `NOT_OWNER`; lệnh Host không đổi |
| B9 giới hạn sửa | Bot sửa lệnh của mình quá ngưỡng | Bị chặn `MODIFY_LIMIT`, 0 request ra MT5; hủy/đóng vẫn gửi được |
| B1 hiển thị | Đổi một mốc UTC sang giờ VN | Đúng UTC+7 |
| B10 | Đo độ trễ khi hỏi giá qua HTTP (T14) | `TBD/POC`: Host chốt ngưỡng sau số đo đầu |
| B11 | 2 test cô lập với Demo 2 chỉ đọc | `ACCOUNT_MISMATCH`; snapshot Demo 2 không đổi |

## 6. Rủi ro

| Rủi ro | Giảm thiểu |
|---|---|
| XM không dùng quy ước "New York + 7" | Phép so offset (B1) phát hiện và chặn ghi dữ liệu; khi đó chuyển sang bảng offset đo thực tế |
| Python 3.12 lỗi ở gói nào đó khi cài thật | Kiểm chứng A1 trước khi viết code; dự phòng 3.11 (đã cài, resolve được) |
| Hàng đợi một luồng làm chậm lệnh ghi | Ưu tiên lệnh ghi; chia nhỏ các lần đọc lịch sử; đo trong T14 |
| Wine trong container không ổn định | T20 chỉ đo; execution v0.0 vẫn chạy native |
| Bỏ kênh đẩy giá khiến tín hiệu chậm | Có số đo T14 làm căn cứ; vẫn giữ sẵn thiết kế `/stream` |
| Demo 2 bị gửi lệnh nhầm | Schema ép `execution_enabled=false`; test chặn từ lớp cấu hình |

## 7. Quyết định của Host (2026-12-24)

| # | Mục | Quyết định |
|---|---|---|
| 1 | A1 | Host báo đã xử lý. `.venv` là 3.12.16; agent bổ sung đầu `requirements.txt` và `requirements.lock` |
| 2 | A5 | Đồng ý mẫu nhật ký quyết định |
| 3 | B1 | Đồng ý "New York + 7" kèm phép so offset. Thêm: hiển thị cho Host bằng giờ Việt Nam (mục 3.2) |
| 4 | B4 | Chấp nhận "nếu là tối ưu nhất": v0.0 chạy native, T20 chỉ đo. Dùng container từ v0.1 **chỉ khi** số đo T20 không kém native; nếu kém thì giữ native |
| 5 | B7 | Đồng ý; Host bật nút AlgoTrading một lần |
| 6 | B9 | Đồng ý T18, kèm giới hạn số lần bot sửa lệnh (mục 3.10) |
| 7 | B10 | Hoãn kênh đẩy giá; ưu tiên các bước triển khai. v0.0 dùng hỏi giá qua HTTP. Thay đổi quyết định ngày 2026-12-11 |
| 8 | B11 | Đồng ý Demo 2 đăng nhập chỉ đọc để test cô lập |

| 9 | B3 | Đồng ý đo margin chỉ đọc trong T11; chọn A/B/C ở §5 sau bước đó |
| 10 | B9 | Giữ ngưỡng 3 lần sửa/ticket, cách nhau ≥ 60 s |
| 11 | Proposal | `APPROVED` |
