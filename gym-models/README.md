# SOA Gym Management — Kiến Trúc Microservices (FastAPI + SQLite + API Gateway)

Hệ thống quản lý phòng tập Gym theo kiến trúc **Microservices (SOA)** bao gồm **6 services độc lập** và **1 API Gateway tập trung**.

---

## 1. Cấu Trúc Thư Mục Backend

```text
gym-models/
├── api-gateway/                      # [PORT 8000] Entry Point tập trung, Reverse Proxy, CORS, Health Check
│   ├── config.py                     # Danh sách URL và Port của các service
│   ├── main.py                       # HTTPX Connection Pooling & Dynamic Routing
│   └── test_gateway.py               # Unit test cho Gateway
├── services/
│   ├── user-service/                 # [PORT 8001] Quản lý User (user.db)
│   ├── membership-service/           # [PORT 8002] Quản lý Member, MembershipPlan (membership.db)
│   ├── class-service/                # [PORT 8003] Quản lý GymClass, ClassSlot (class.db)
│   ├── booking-service/              # [PORT 8004] Quản lý Booking (booking.db)
│   ├── billing-service/              # [PORT 8005] Quản lý Invoice, Payment (billing.db)
│   └── attendance-service/           # [PORT 8006] Quản lý AttendanceRecord (attendance.db)
├── run_all.py                        # Script khởi chạy đồng thời 7 tiến trình
├── run_all.bat                       # Script 1-click khởi chạy cho Windows
├── test_e2e_system.py                # Bộ test tích hợp toàn diện End-to-End
└── requirements.txt                  # Thư viện phụ thuộc
```

---

## 2. Danh Mục Service & Port

| Module / Service | Cổng (Port) | Database File | Models đảm nhiệm |
| :--- | :--- | :--- | :--- |
| **API Gateway** | **8000** | *(None)* | Reverse Proxy, Swagger UI tổng, Health Check |
| **User Service** | **8001** | `user.db` | `User` |
| **Membership Service** | **8002** | `membership.db` | `Member`, `MembershipPlan` |
| **Class Service** | **8003** | `class.db` | `GymClass`, `ClassSlot` |
| **Booking Service** | **8004** | `booking.db` | `Booking` |
| **Billing Service** | **8005** | `billing.db` | `Invoice`, `Payment` |
| **Attendance Service** | **8006** | `attendance.db` | `AttendanceRecord` |

---

## 3. Hướng Dẫn Khởi Chạy

### Cách 1: Sử dụng Python Runner (Khuyên dùng)
```bash
cd gym-models
python run_all.py
```

### Cách 2: Nhấp đúp chuột vào file `run_all.bat` (Windows)
File `run_all.bat` sẽ tự động kích hoạt môi trường và khởi chạy toàn bộ 6 microservices cùng API Gateway.

- 👉 **Swagger UI tập trung**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- 👉 **Kiểm tra trạng thái hệ thống**: [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)
- 👉 **Tắt hệ thống**: Bấm `Ctrl + C` trên cửa sổ dòng lệnh để tắt đồng thời tất cả các tiến trình con an toàn.

---

## 4. Chạy Kiểm Thử Tích Hợp (E2E Tests)
```bash
cd gym-models
pytest test_e2e_system.py -v
```
---

## 5. Chạy Backend bằng Docker Compose

Từ thư mục gốc repository:

```bash
docker compose up --build
```

Docker Compose tạo 6 microservice, 1 API Gateway và 1 frontend trên cùng mạng `gym-network`.
Gateway gọi các service bằng tên container, ví dụ `http://user-service:8001`.
SQLite của mỗi service được lưu trong một named volume riêng.

- Frontend: `http://localhost:5173`
- Swagger Gateway: `http://127.0.0.1:8000/docs`
- Health check: `http://127.0.0.1:8000/health`

Dừng hệ thống:

```bash
docker compose down
```

Xóa cả dữ liệu SQLite:

```bash
docker compose down -v
```

## 6. VNPay Sandbox

Điền thông tin tài khoản Sandbox vào `gym-models/.env`:

```env
VNPAY_TMN_CODE=your_sandbox_tmn_code
VNPAY_HASH_SECRET=your_sandbox_hash_secret
```

Hội viên chọn gói tập và xác nhận đăng ký để chuyển sang VNPay Sandbox.
Hệ thống tạo hóa đơn chờ thanh toán; gói chỉ được kích hoạt sau khi nhận
và xác thực kết quả thanh toán thành công từ VNPay. Nếu hủy hoặc thanh toán
thất bại, gói hiện tại không thay đổi; hóa đơn còn nợ có thể được thanh toán
trong mục Lịch sử giao dịch.
Nếu thanh toán thành công nhưng dịch vụ hội viên tạm thời không khả dụng,
chọn **Thử kích hoạt lại** tại hóa đơn trong Lịch sử giao dịch; không thanh toán lần nữa.

Tạo URL thanh toán cho một hóa đơn chưa thanh toán:

```http
POST http://localhost:8000/api/payments/vnpay/create
Content-Type: application/json

{"invoice_id": 2}
```

Mở `payment_url` được trả về để thực hiện thanh toán trên VNPay Sandbox.

