# SOA Gym Management

Hệ thống quản lý phòng tập, từ tài khoản và gói hội viên đến lớp tập, đặt chỗ, điểm danh và thanh toán.

## Bản triển khai

[Mở ứng dụng SOA Gym Management](https://gym.imkhoa.io.vn/)

## Tài khoản dùng thử

Hệ thống tạo sẵn ba tài khoản sau khi khởi động với cơ sở dữ liệu người dùng trống.

| Vai trò | Email | Mật khẩu |
| --- | --- | --- |
| Quản trị viên | `admin@gym.com` | `password123` |
| Huấn luyện viên | `trainer.nam@gym.com` | `password123` |
| Hội viên | `member.an@gym.com` | `password123` |

## Cấu trúc dự án

- `backend/` chứa API Gateway và 6 microservice dùng FastAPI và SQLite.
- `frontend/` chứa giao diện React, Vite và Bootstrap.
- `monitoring/` chứa cấu hình Prometheus và Grafana.

## Chạy bằng Docker Compose

Từ thư mục gốc, sao chép `.env.example` thành `.env` và `backend/.env.example` thành `backend/.env` nếu các tệp này chưa có. Đặt giá trị riêng cho `JWT_SECRET_KEY` và `GRAFANA_ADMIN_PASSWORD` trong `.env`.

```sh
docker compose up --build -d
```

- [Giao diện](http://localhost:5173) · [Swagger](http://127.0.0.1:8000/docs) · [Trạng thái API](http://127.0.0.1:8000/health)
- [Prometheus](http://127.0.0.1:9090/targets) · [Grafana](http://127.0.0.1:3000/d/gym-services)

Dùng `docker compose down` để dừng hệ thống. Để thử thanh toán VNPay Sandbox, điền `VNPAY_TMN_CODE` và `VNPAY_HASH_SECRET` trong `backend/.env`.

## Chạy trên máy local

Mở hai terminal từ thư mục gốc.

**Backend**

```sh
python -m pip install -r backend/requirements.txt
python backend/run_all.py
```

**Frontend**

```sh
cd frontend
npm ci
npm run dev
```

## Kiểm thử tích hợp

Dừng backend đang chạy để giải phóng các cổng 8000–8006. Từ thư mục gốc, chạy:

```sh
python -m pytest backend/test_e2e_system.py -q
```
