# Moonie v0.0 — Sơ đồ kiến trúc

Vẽ lại từ `docs/poc_v0_0_plan.md` (APPROVED 2026-12-24). Plan là nguồn chính; nếu sơ đồ lệch với plan thì theo plan.

| File | Nội dung | Đọc khi |
|---|---|---|
| [01_overview.md](01_overview.md) | Toàn hệ thống: Host, Linux, Wine, XM, dữ liệu | Mới vào dự án |
| [02_linux_gateway.md](02_linux_gateway.md) | Gateway trên Linux: chuỗi kiểm tra lệnh, health, lưu trữ | Viết code Gateway |
| [03_wine_worker.md](03_wine_worker.md) | Worker trong Wine: khởi động, hàng đợi, một luồng MT5 | Viết code worker |
| [04_order_flow.md](04_order_flow.md) | Một lệnh đi từ đầu tới cuối; trạng thái intent | Viết / test vòng đời lệnh |
| [05_accounts_deploy.md](05_accounts_deploy.md) | Tài khoản, secret, giờ, triển khai v0.0 → v0.1 | Cấu hình, vận hành |

**Cách xem:** sơ đồ viết bằng Mermaid. GitHub hiển thị trực tiếp; trong VS Code cần extension "Markdown Preview Mermaid Support".

**Ký hiệu chung:**
- Nét liền: có trong v0.0. Nét đứt: chỉ đọc, hoãn, hoặc từ v0.1.
- Hộp đỏ: bị chặn / không được chạm. Chữ `IN_HOA`: reason code.
