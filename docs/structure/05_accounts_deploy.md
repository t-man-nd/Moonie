# 05 — Tài khoản, giờ, triển khai

## Tài khoản và quyền

```mermaid
flowchart LR
    subgraph SEC["accounts/ · quyền 600 · gitignore"]
        DJ["demo.json"]
        SJ["sandbox.json"]
        LJ["live.json"]
    end
    DJ --> D1["Demo 1<br/><b>đọc + ghi</b><br/>mọi test POC"]
    DJ --> D2["Demo 2<br/>chỉ đọc<br/>test cô lập"]
    DJ --> D3["Demo 3<br/>chưa dùng"]
    SJ --> SB["Sandbox nghiên cứu<br/>quy tắc Demo<br/>không test POC"]
    LJ -.-x LV["Live<br/>không mở"]

    classDef ok fill:#dfd,stroke:#090
    classDef ro fill:#ffe9c4,stroke:#c80
    classDef blocked fill:#fdd,stroke:#c00,color:#900
    class D1 ok
    class D2,D3,SB ro
    class LV,LJ blocked
```

`configs/accounts.yaml` (gitignore) cho mỗi tài khoản: `account_ref`, `mode`, `expected_login`, `expected_server`, `terminal_path`, `secret_ref`, `execution_enabled`, `magic`. Schema ép: LIVE và Demo 2 `execution_enabled=false`, `magic` ≠ 0 và không trùng.

## Giờ

```mermaid
flowchart LR
    A["Giờ server XM<br/>GMT+2 / GMT+3"] -->|"− 7h, gán America/New_York"| B["<b>UTC</b><br/>lưu trữ, so sánh,<br/>tuổi giá"]
    B -->|"+ 7h, Asia/Ho_Chi_Minh"| C["Giờ Việt Nam<br/>hiển thị cho Host"]
    N["NTP (timedatectl)"] -.->|"không đồng bộ → CLOCK_UNSYNCED"| B
    T["tick.time_msc vs giờ máy"] -.->|"lệch → TIME_OFFSET_MISMATCH"| A
```

Lưu cả `server_time` gốc và giờ UTC.

## Triển khai

```mermaid
flowchart TB
    subgraph V00["v0.0 — native"]
        direction LR
        N1["Gateway + CLI + Collector<br/>systemd user service"] --> N2["Wine prefix Demo 1<br/>worker + terminal"]
        N1 -.-> N3["Wine prefix Demo 2<br/>chỉ đọc"]
        N4["T20: Demo 1 trong 1 container<br/>chỉ đo, không gửi lệnh"]
    end

    subgraph V01["v0.1 — container (chỉ khi T20 không kém native)"]
        direction LR
        subgraph EXEC["mạng 'exec' (internal)"]
            C1["mt5-demo1<br/>wine + xvfb + worker"]
            C2["mt5-demo2<br/>wine + xvfb + worker"]
            GWC["gateway<br/>127.0.0.1 + token"]
            GWC --> C1
            GWC --> C2
        end
        subgraph TRAIN["mạng 'train'"]
            TR["trainer ML/RL<br/>--cpus · --memory<br/>chỉ đọc Parquet"]
        end
        TR -.-x GWC
    end

    V00 -->|"số đo T15 + T20"| V01
```

Tài nguyên: execution được ưu tiên CPU; training lấy phần còn lại và bị tạm dừng trước khi ảnh hưởng execution. Ngưỡng cụ thể `TBD/POC`.
