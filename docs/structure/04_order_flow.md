# 04 — Vòng đời một lệnh

## Đặt lệnh: bình thường và khi timeout

```mermaid
sequenceDiagram
    autonumber
    actor H as Host / CLI
    participant G as Gateway
    participant D as SQLite
    participant W as Worker
    participant M as MT5 / XM

    H->>G: submit(intent, idempotency_key)
    G->>G: chuỗi kiểm tra (file 02)
    G->>D: ghi intent SUBMITTING (trước khi gửi)
    G->>W: lệnh + max_quote_age_ms, max_spread_points, deviation
    W->>M: symbol_info_tick → order_check → order_send
    alt có phản hồi
        M-->>W: retcode, ticket
        W-->>G: kết quả
        G->>D: ACCEPTED / REJECTED
        G-->>H: kết quả
    else timeout 10 s / Gateway chết
        G->>D: UNKNOWN
        Note over G: chặn mọi lệnh mở mới
        G->>W: reconcile: orders · deals · positions
        W->>M: orders_get, history_*, positions_get
        W-->>G: tìm theo magic + comment "mn:…"
        G->>D: RECONCILED
    end
    H->>G: gửi lại cùng key
    G-->>H: trả kết quả cũ, không gửi lần hai
```

## Trạng thái intent

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> SUBMITTING: qua chuỗi kiểm tra, ghi SQLite
    NEW --> BLOCKED: trượt kiểm tra (reason code)
    SUBMITTING --> ACCEPTED: broker nhận
    SUBMITTING --> REJECTED: broker / worker từ chối
    SUBMITTING --> UNKNOWN: timeout, crash
    UNKNOWN --> RECONCILED: reconcile tìm ra kết quả
    ACCEPTED --> [*]
    REJECTED --> [*]
    RECONCILED --> [*]
    BLOCKED --> [*]
```

## Restart

```mermaid
flowchart LR
    A(["Gateway khởi động"]) --> B["Lock BẬT mặc định"]
    B --> C["Nạp stop + bộ đếm risk<br/>+ bộ đếm sửa lệnh từ SQLite"]
    C --> D["Reconcile orders/deals/positions"]
    D --> E{"Stop đang bật?"}
    E -->|"có"| F["Giữ khóa<br/>không tự mở"]
    E -->|"không"| G(["Mở quyền ghi"])
```

## Ai được động vào lệnh nào

| Lệnh | magic | Bot đọc | Bot sửa / hủy / đóng |
|---|---|---|---|
| Lệnh bot (có intent trong SQLite) | magic của account | Có | Có. Sửa tối đa 3 lần, cách ≥ 60 s; hủy/đóng không giới hạn |
| Lệnh Host tự đặt | 0 | Có, để tính exposure | Không — `NOT_OWNER` |
| Lệnh trùng symbol | — | — | Không mở — `DUPLICATE_EXPOSURE` (mỗi symbol một lệnh bot) |
