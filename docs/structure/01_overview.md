# 01 — Toàn hệ thống

```mermaid
flowchart LR
    Host(["👤 Host"])

    subgraph LINUX["🐧 Linux native · Python 3.12"]
        CLI["moonie CLI"]
        GW["<b>Gateway</b><br/>mọi logic an toàn"]
        COL["Collector<br/>nến · tick · snapshot"]
        DB[("SQLite WAL<br/>intent · stop · bộ đếm")]
        PQ[("~/moonie-data<br/>Parquet · JSON · log")]
    end

    subgraph W1["🍷 Wine prefix · Demo 1"]
        WK1["mt5_worker"]
        T1["MT5 terminal<br/>portable"]
    end

    subgraph W2["🍷 Wine prefix · Demo 2"]
        WK2["mt5_worker"]
        T2["MT5 terminal"]
    end

    XM[("🌐 XM server")]
    SEC[/"accounts/*.json · quyền 600"/]
    LIVE[/"live.json"/]

    Host --> CLI --> GW
    COL --> GW
    GW --- DB
    COL --> PQ
    GW == "HTTP 127.0.0.1 + token<br/>đọc + ghi" ==> WK1
    GW -. "chỉ đọc" .-> WK2
    WK1 --> T1 --> XM
    WK2 --> T2 --> XM
    SEC --> WK1
    SEC --> WK2
    LIVE -. "không mở" .-x WK1

    classDef blocked fill:#fdd,stroke:#c00,color:#900
    class LIVE blocked
```

**Đọc nhanh:**
- **Gateway (Linux)** quyết định mọi thứ: đúng tài khoản, đúng mode, chống trùng, stop, pre-check, đối soát.
- **Worker (Wine)** chỉ dịch lệnh sang gói `MetaTrader5`. Nó vẫn tự kiểm tra lần hai (login, magic, giá) trước khi gửi.
- **Mỗi tài khoản = một Wine prefix + một terminal + một worker.** Các tài khoản chạy song song.
- **Chỉ Demo 1 được gửi lệnh.** Demo 2 chỉ đọc để test cô lập. Sandbox không có worker broker. `live.json` không bao giờ được mở.
- **Lấy giá:** Linux hỏi worker qua HTTP. Kênh worker đẩy giá sang Linux đã hoãn.

## Ranh giới tin cậy

```mermaid
flowchart TB
    A["Host"] -->|"lệnh tay, nút AlgoTrading,<br/>nhập secret"| B
    subgraph B["Máy Ubuntu"]
        direction LR
        C["Linux: Gateway, CLI, Collector"] -->|"chỉ 127.0.0.1 + token"| D["Wine: worker + terminal"]
    end
    D -->|"Internet"| E["XM"]
    F["Training ML/RL<br/>(sau v0.0)"] -. "không có đường tới Gateway" .-x C

    classDef blocked fill:#fdd,stroke:#c00,color:#900
    class F blocked
```
