# 02 — Gateway trên Linux

## Thành phần

```mermaid
flowchart LR
    CLI["moonie CLI"] --> API
    COL["Collector"] --> API

    subgraph GW["Gateway service"]
        API["API<br/>health · account_identity · symbol_info<br/>bars · ticks · submit · modify_pending<br/>cancel_pending · close_position<br/>reconcile · stop"]
        CFG["Config + schema<br/>accounts.yaml"]
        CHK["Chuỗi kiểm tra<br/>(xem dưới)"]
        STORE["Intent store"]
        REC["Reconcile"]
        HL["Health"]
        API --> CHK --> STORE
        CFG --> CHK
        REC --> STORE
        HL --> CHK
    end

    STORE --- DB[("SQLite WAL")]
    STORE -->|"HTTP + token"| WK["mt5_worker"]
    REC -->|"orders · deals · positions"| WK
    HL -->|"health"| WK
    COL --> PQ[("Parquet<br/>raw/bars · raw/ticks<br/>snapshots · logs")]
```

## Chuỗi kiểm tra cho một lệnh ghi

Lệnh đi từ trên xuống. Trượt ở bước nào thì dừng ở đó, trả reason code, **0 request ra MT5**.

```mermaid
flowchart TB
    IN(["Lệnh ghi<br/>account_ref · mode · idempotency_key"]) --> A
    A{"Tài khoản & mode<br/>được phép ghi?"} -->|"LIVE · SANDBOX · Demo 2"| X1["Chặn"]
    A --> B{"Health OK?"}
    B -->|"DISCONNECTED · CLOCK_UNSYNCED<br/>TERMINAL_TRADE_DISABLED<br/>TIME_OFFSET_MISMATCH"| X2["Chặn"]
    B --> C{"Key đã có?"}
    C -->|"có"| R0["Trả kết quả cũ,<br/>không gửi lại"]
    C --> D{"Stop bật?"}
    D -->|"mở / tăng rủi ro"| X3["Chặn"]
    D -->|"hủy pending: luôn cho qua"| H
    D --> E{"Có intent UNKNOWN?"}
    E -->|"có"| X4["Chặn tới khi reconcile"]
    E --> F{"Loại lệnh"}
    F -->|"mở mới"| G1{"Đã có lệnh bot<br/>trên symbol?"}
    G1 -->|"có"| X5["DUPLICATE_EXPOSURE"]
    G1 --> G2{"Lệnh: lot ≤ 0.01 · min lot<br/>stop · R:R ≥ 1.5 · margin"}
    G2 -->|"không đạt"| X6["LOT_ABOVE_CAP,<br/>VOLUME_BELOW_MIN, ..."]
    G2 --> G3{"Bộ đếm profile:<br/>lỗ ngày ≤ 3% · tuần ≤ 6%<br/>rủi ro mở ≤ 3% · ≤ 3 vị thế"}
    G3 -->|"vượt"| X9["DAILY_LOSS_LIMIT,<br/>WEEKLY_LOSS_LIMIT, ..."]
    F -->|"sửa / hủy / đóng"| O{"Lệnh của bot?<br/>magic + intent"}
    O -->|"không"| X7["NOT_OWNER"]
    O -->|"sửa"| M{"≤ 3 lần và<br/>cách ≥ 60 s?"}
    M -->|"không"| X8["MODIFY_LIMIT"]
    O -->|"hủy / đóng"| H
    M --> H
    G3 --> H
    H["Ghi intent SUBMITTING<br/>vào SQLite TRƯỚC"] --> OUT(["Gửi worker"])

    classDef blocked fill:#fdd,stroke:#c00,color:#900
    class X1,X2,X3,X4,X5,X6,X7,X8,X9 blocked
```

**Khi bật stop:** Gateway tự gửi lệnh hủy cho mọi pending của bot, giữ vị thế và SL, không đụng lệnh Host.

## Lưu trữ

| Nơi | Chứa | Giữ qua restart |
|---|---|---|
| `state/gateway.sqlite` | intent, idempotency key, stop, equity đầu ngày/tuần, bộ đếm sửa lệnh, ticket của bot, ánh xạ comment ↔ intent | Có |
| `raw/bars/broker=XM/symbol=…/tf=…/date=….parquet` | nến, có `server_time` + giờ UTC | Có |
| `raw/ticks/…`, `snapshots/symbol_info/*.json` | tick, thông số hợp đồng | Có |
| `logs/` | log đã che password/token | Có |
