# 03 — Worker trong Wine

Worker là Windows Python 3.12 + `MetaTrader5`, chỉ dùng thư viện chuẩn (`http.server`). Không tự quyết định giao dịch.

## Khởi động

```mermaid
flowchart TB
    S(["Khởi động"]) --> A{"File secret là live.json?"}
    A -->|"có"| X0["Từ chối, không mở file"]
    A --> B["Đọc demo.json / sandbox.json"]
    B --> C["initialize(path, login,<br/>password, server, timeout)"]
    C --> D{"account_info khớp<br/>login + server cấu hình?"}
    D -->|"không"| X1["ACCOUNT_MISMATCH<br/>từ chối khởi động"]
    D --> E{"trade_allowed và<br/>trade_expert?"}
    E -->|"không"| RO1["Chỉ đọc<br/>TERMINAL_TRADE_DISABLED"]
    E --> F{"Build terminal<br/>giống lần trước?"}
    F -->|"khác"| RO2["Chỉ đọc<br/>chờ Host xác nhận"]
    F --> G{"Offset giờ đo được<br/>= New York + 7?"}
    G -->|"lệch"| X2["TIME_OFFSET_MISMATCH<br/>dừng ghi dữ liệu"]
    G --> OK(["Sẵn sàng đọc + ghi"])

    classDef blocked fill:#fdd,stroke:#c00,color:#900
    classDef ro fill:#ffe9c4,stroke:#c80
    class X0,X1,X2 blocked
    class RO1,RO2 ro
```

Mất kết nối khi đang chạy → `DISCONNECTED`, thử lại có giới hạn + backoff, sau đó chạy lại chuỗi trên.

## Khi chạy: một luồng gọi MT5

```mermaid
flowchart LR
    GW["Gateway"] -->|"HTTP + token"| HTTP["HTTP server<br/>127.0.0.1<br/>(nhiều luồng)"]
    HTTP --> Q{{"Hàng đợi có giới hạn<br/>GHI ưu tiên trước ĐỌC"}}
    Q -->|"đầy"| BUSY["WORKER_BUSY"]
    Q --> MT["<b>Luồng MT5 duy nhất</b>"]
    MT --> T["MT5 terminal"]

    classDef blocked fill:#fdd,stroke:#c00,color:#900
    class BUSY blocked
```

Một terminal chỉ có một kết nối tới gói `MetaTrader5`, nên mọi lời gọi đi qua một luồng để không lẫn kết quả.

## Một lệnh ghi trong luồng MT5 (liền một mạch)

```mermaid
flowchart TB
    A(["Lệnh từ hàng đợi"]) --> B{"login/server<br/>vẫn đúng?"}
    B -->|"không"| X1["ACCOUNT_MISMATCH"]
    B --> C{"Loại lệnh"}
    C -->|"sửa / hủy / đóng"| D{"Đọc lại ticket:<br/>magic khớp?"}
    D -->|"không"| X2["NOT_OWNER"]
    D -->|"hủy pending"| SEND
    D -->|"sửa / đóng"| E
    C -->|"mở mới"| L{"volume ≤ max_lot?"}
    L -->|"không"| X5["LOT_ABOVE_CAP"]
    L --> E["symbol_info_tick"]
    E --> F{"Tuổi giá ≤ max_quote_age_ms<br/>spread ≤ max_spread_points?"}
    F -->|"không"| X3["QUOTE_STALE /<br/>SPREAD_TOO_WIDE"]
    F --> G["order_check"]
    G -->|"lỗi"| X4["Từ chối + retcode"]
    G --> SEND["order_send<br/>với đúng giá vừa đọc"]
    SEND --> R(["Trả kết quả cho Gateway"])

    classDef blocked fill:#fdd,stroke:#c00,color:#900
    class X1,X2,X3,X4,X5 blocked
```
