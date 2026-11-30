# Gym Management

FastAPI, SQLite và React. Backend nằm trong `gym-monolith/`, giao diện nằm trong `frontend/`.

## Khởi chạy

Sao chép `gym-monolith/.env.example` thành `gym-monolith/.env`. Khi khởi động, backend tự tạo bảng trong database SQLite riêng tại `gym-monolith/gym_monolith.db`. Nếu muốn lưu ở đường dẫn khác, đặt `MONOLITH_DATABASE_URL` trong file cấu hình này.

Với database mới, chọn một cách khởi tạo.

- Để chạy demo, đặt `SEED_DEMO_DATA=true`. Bộ seed của monolith tạo tài khoản, gói tập, lớp, lịch tập và dữ liệu giao dịch mẫu. Ba tài khoản `admin@gym.com`, `trainer@gym.com` và `member@gym.com` cùng dùng mật khẩu `password123`. Chỉ dùng các tài khoản này cho môi trường demo.
- Để bắt đầu với dữ liệu nghiệp vụ trống, điền `BOOTSTRAP_ADMIN_EMAIL` và `BOOTSTRAP_ADMIN_PASSWORD` có ít nhất 12 ký tự. Có thể bỏ hai biến bootstrap sau khi tài khoản đã được tạo. Khi đặt `ENVIRONMENT=production`, dùng `JWT_SECRET_KEY` riêng có ít nhất 32 ký tự và giữ `SEED_DEMO_DATA=false`.

```bash
cd gym-monolith
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload --port 8000
```

Trong một terminal khác, chạy từ thư mục gốc.

```bash
cd frontend
npm ci
npm run dev
```

Giao diện chạy tại `http://localhost:5173`. Vite chuyển request `/api` đến backend. API có Swagger tại `http://127.0.0.1:8000/docs` và kiểm tra trạng thái tại `/health`.

Chạy kiểm thử backend từ thư mục gốc bằng `python -m pytest gym-monolith`.

## VNPay

Điền `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET`, URL trả về `VNPAY_RETURN_URL` và URL giao diện `VNPAY_RESULT_URL`. Khi hội viên xác nhận đăng ký gói, ứng dụng tạo hóa đơn và chuyển đến VNPay; gói chỉ được kích hoạt sau khi thanh toán đủ. Nếu chưa thanh toán, hội viên có thể thử lại từ Lịch sử giao dịch. Đăng ký URL HTTPS công khai kết thúc bằng `/api/payments/vnpay/ipn` với VNPay. Endpoint IPN ghi nhận thanh toán. Return URL đưa người dùng về giao diện. Quản trị viên cũng có thể ghi nhận thanh toán tại quầy từ trang Thanh toán.
