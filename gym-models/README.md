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

### Trạng thái lỗi và khôi phục

- Thông báo trên giao diện sử dụng tiếng Việt. Khi phiên đăng nhập hết hạn,
  người dùng cần đăng nhập lại.
- Nếu không tải được dữ liệu, hãy dùng nút **Thử lại** hoặc **Làm mới** sau khi
  dịch vụ phục hồi. Không xem dữ liệu chưa tải được là danh sách trống.
- Khi ca tập hết chỗ, trạng thái **danh sách chờ** không đồng nghĩa với đã có
  chỗ xác nhận. Kiểm tra lại trạng thái đặt chỗ trước khi đến tập.
- Nếu VNPay báo đã thanh toán nhưng gói chưa kích hoạt, mở lịch sử giao dịch
  và chọn **Thử kích hoạt lại**. Không thanh toán lần nữa cho giao dịch đó.
- Nếu chưa xác minh được kết quả VNPay, hệ thống không tạo lượt thanh toán
  mới để tránh thanh toán trùng. Thử kiểm tra lại hoặc liên hệ phòng tập.
  Billing sử dụng `VNPAY_QUERY_URL` để đối soát; mặc định là endpoint
  Sandbox. Khi triển khai môi trường khác, cấu hình URL phù hợp với VNPay.
---

## 5. Chạy hệ thống bằng Docker Compose

Từ thư mục gốc repository, tạo hai file cấu hình và đặt secret riêng:

```bash
cp .env.example .env
[ -f gym-models/.env ] || cp gym-models/.env.example gym-models/.env
```

Trong `.env` ở gốc, thay `JWT_SECRET_KEY` và `GRAFANA_ADMIN_PASSWORD` bằng hai
giá trị khác nhau, mỗi giá trị tạo bằng `openssl rand -hex 32`. Sau đó:

File `gym-models/.env` chứa cấu hình VNPay dùng chung cho backend chạy local
và billing container. Các cổng, URL nội bộ và database local đã có mặc định
trong code; chỉ thêm biến tương ứng khi cần thay đổi. Không đặt
`BILLING_DATABASE_URL` cho cấu hình Compose mặc định vì biến này ưu tiên hơn
`DATABASE_URL` và có thể khiến billing không dùng volume dữ liệu của container.

```bash
docker compose up --build -d
```

Docker Compose chạy 6 microservice, 1 API Gateway, frontend, Prometheus và Grafana trên mạng `gym-network`.
Gateway gọi các service bằng tên container, ví dụ `http://user-service:8001`.
SQLite của mỗi service được lưu trong một named volume riêng.

- Frontend: `http://localhost:5173`
- Swagger Gateway: `http://127.0.0.1:8000/docs`
- Health check: `http://127.0.0.1:8000/health`
- Prometheus Targets: `http://127.0.0.1:9090/targets`
- Grafana **Gym Services Overview**: `http://127.0.0.1:3000/d/gym-services`

### Giám sát và demo

Grafana tự nạp nguồn dữ liệu Prometheus và dashboard. Đăng nhập bằng user `admin`
và `GRAFANA_ADMIN_PASSWORD` trong `.env` ở gốc. Biến mật khẩu chỉ áp dụng khi
Grafana khởi tạo lần đầu; mật khẩu sau đó được lưu trong volume của Grafana.

1. Đợi Prometheus thu thập metrics, sau đó kiểm tra cả 7 target đều `UP` trong trang
   Targets. Mỗi target tương ứng với Gateway hoặc một microservice.
2. Đăng nhập ứng dụng và mở trang lớp tập vài lần, qua ít nhất hai chu kỳ thu thập
   15 giây. Có thể dùng Swagger để gọi `GET /api/gym-classes` với Bearer token.
   Trong Grafana, dùng bộ lọc **Service** để xem trạng thái, request/giây, tỷ lệ lỗi
   `5xx` và độ trễ p95 của Gateway và Class service.
3. Trong môi trường demo, chạy `docker compose stop class-service`, rồi gọi lại
   `GET /api/gym-classes`. Gateway trả `503` và Grafana hiển thị Class service
   `DOWN` sau lần thu thập kế tiếp. Bộ đếm lỗi của Gateway đã có giá trị ban đầu
   từ lúc khởi động, nên lần lỗi đầu tiên có thể hiện trên biểu đồ nếu Prometheus
   đã thu thập được mẫu trước đó.
4. Chạy `docker compose start class-service` rồi kiểm tra API trả `200` và trạng
   thái Class service trở về `UP`. Biểu đồ lỗi dùng cửa sổ 5 phút nên vẫn hiển
   thị lỗi vừa xảy ra cho đến khi các mẫu đó rời khỏi cửa sổ.

Dừng hệ thống:

```bash
docker compose down
```

Xóa các volume dữ liệu SQLite, Prometheus và Grafana:

```bash
docker compose down -v
```

### Deploy lên EC2 với domain

Các cổng Compose chỉ bind vào `127.0.0.1` trên EC2. Cấu hình DNS bản ghi A trỏ
domain tới IP public hoặc Elastic IP của EC2; mở inbound TCP 80 và 443 trong
Security Group. Chỉ cho SSH từ IP quản trị; không mở các cổng service hay monitoring.

1. Cài Docker Compose plugin, Nginx và Certbot với plugin Nginx trên EC2.
2. Tạo `.env` ở gốc như hướng dẫn trên. Trong `gym-models/.env`, giữ thông tin
   VNPay sandbox của bạn và sửa:

   ```dotenv
   VNPAY_RETURN_URL=https://gym.example.com/api/payments/vnpay/return
   FRONTEND_URL=https://gym.example.com
   ```

   Thay `gym.example.com` bằng domain thực tế. Không commit hai file `.env`.
   **Trước khi mở ứng dụng ra Internet:** database user mới tự tạo các tài khoản
   demo `admin@gym.com`, `trainer.nam@gym.com`, `member.an@gym.com` với mật khẩu
   `password123`. Sau khi chạy Compose, dùng SSH tunnel tới cổng 5173 để đăng
   nhập và đổi mật khẩu từng tài khoản hoặc vô hiệu hóa tài khoản không dùng.
   Với database đã tồn tại, kiểm tra và xử lý cả các tài khoản demo cũ; khởi
   động lại hay đổi JWT secret không làm thay đổi mật khẩu trong database.
3. Khởi chạy `docker compose up --build -d`. Trên Nginx của EC2, tạo server
   HTTP sau, thay domain, kiểm tra `sudo nginx -t` và reload Nginx:

   ```nginx
   server {
       listen 80;
       server_name gym.example.com;

       location / {
           proxy_pass http://127.0.0.1:5173;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
       }
   }
   ```

   Nếu EC2 đã có Nginx hoặc reverse proxy, tích hợp vào cấu hình hiện tại thay
   vì tạo server trùng domain. Đảm bảo cổng 80/443 không bị service khác chiếm.
4. Sau khi DNS hoạt động, chạy `sudo certbot --nginx -d gym.example.com` để
   cấp HTTPS và cấu hình chuyển hướng HTTP. Kiểm tra gia hạn bằng
   `sudo certbot renew --dry-run`.
5. Mở `https://gym.example.com`, đăng nhập và kiểm tra các chức năng; nếu dùng
   VNPay, thực hiện một giao dịch sandbox và kiểm tra URL quay về. Kiểm tra
   `docker compose ps` và `docker compose logs` nếu gặp lỗi.

Để xem monitoring từ máy cá nhân, tạo SSH tunnel (thay user và địa chỉ EC2):

```bash
ssh -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 user@ec2-host
```

Sau đó mở `http://localhost:3000` và `http://localhost:9090/targets`. SQLite,
Grafana và Prometheus dùng named volumes; cần sao lưu dữ liệu và không dùng
`docker compose down -v` nếu muốn giữ dữ liệu.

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

