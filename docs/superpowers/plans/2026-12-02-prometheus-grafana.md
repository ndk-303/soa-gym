# Prometheus và Grafana Implementation Plan

> **Thực hiện theo từng nhóm công việc** bằng superpowers:executing-plans. Các ô kiểm ghi lại kết quả xác minh sau mỗi nhóm.

**Mục tiêu** — Sau khi khởi chạy Docker Compose, Prometheus thu thập metrics từ API Gateway và sáu microservice. Grafana tự nạp dashboard giám sát và hiển thị dữ liệu theo service.

**Kiến trúc** — Mỗi ứng dụng FastAPI cung cấp `GET /metrics`. Prometheus thu thập qua mạng `gym-network` mỗi 15 giây. Grafana truy vấn Prometheus qua `http://prometheus:9090` và render dashboard qua giao diện riêng.

**Công nghệ** — FastAPI, `prometheus-fastapi-instrumentator`, Docker Compose, Prometheus, PromQL và Grafana.

**Căn cứ** — Mục Giám sát hệ thống trong `rubric-finalproject.pdf`, cùng kiến trúc tại [đặc tả dự án](../specs/2026-10-18-gym-microservices-design.md).

## Phạm vi và quyết định triển khai

- Dashboard cục bộ dùng `127.0.0.1:3000` cho Grafana và `127.0.0.1:9090` cho Prometheus. Mục tiêu của kế hoạch là giám sát và demo qua Compose.
- Cấu hình thu thập, nguồn dữ liệu và dashboard được lưu trong repo. Ghim tag cụ thể cho hai image và phiên bản thư viện tương thích với FastAPI/Starlette khi xác minh build.
- Dùng nhãn `job` để phân biệt các service. Dùng mẫu route của FastAPI cho nhãn `handler` và tránh URL thô, ID, token hay dữ liệu hội viên trong nhãn.
- Thống kê lưu lượng loại các lượt gọi `/health` và `/metrics`. Các biểu đồ phân biệt lưu lượng qua Gateway với lưu lượng tại từng service để tránh cộng trùng một request qua nhiều lớp.
- React tiếp tục phục vụ giao diện quản lý gym. Grafana phục vụ giao diện giám sát. Phạm vi ngoài kế hoạch gồm cảnh báo, log tập trung và triển khai Internet.

## Bản đồ file

| File | Trách nhiệm |
|---|---|
| `gym-models/requirements.txt` | Khai báo thư viện instrumentation dùng chung. |
| `gym-models/api-gateway/main.py`, `gym-models/services/{user,membership,class,booking,billing,attendance}-service/main.py` | Đăng ký middleware và route metrics cho từng ứng dụng. |
| `docker-compose.yml` | Chạy hai container giám sát trên `gym-network`, gắn cấu hình và volume. |
| `monitoring/prometheus/prometheus.yml` | Khai báo bảy job và chu kỳ thu thập. |
| `monitoring/grafana/provisioning/datasources/prometheus.yml` | Khai báo nguồn dữ liệu Prometheus và UID `gym-prometheus`. |
| `monitoring/grafana/provisioning/dashboards/gym.yml` | Nạp dashboard từ thư mục JSON được mount. |
| `monitoring/grafana/dashboards/gym-services.json` | Dashboard UID `gym-services`, biến lọc service và bốn panel. |
| `gym-models/README.md` | Hướng dẫn khởi chạy, xác minh và demo phục hồi. |

## 1. Công bố metrics từ FastAPI

- [x] Bổ sung kiểm thử `test_gateway_exposes_http_metrics` vào `gym-models/api-gateway/test_gateway.py`. Gọi route `/` rồi kiểm tra `GET /metrics` trả `200`, có `http_requests_total` và `http_request_duration_seconds_bucket`. Chạy test để xác nhận thiếu endpoint ở trạng thái ban đầu.
- [x] Thêm Instrumentator cho Gateway và sáu service. Giữ nhóm mã HTTP mặc định như `2xx` và `5xx`, loại `/health` và `/metrics` bằng mẫu khớp chính xác, ẩn endpoint metrics khỏi OpenAPI. Đăng ký endpoint này trước route proxy bắt mọi đường dẫn của Gateway.
- [x] Chạy lại test Gateway. Trong một lượt kiểm tra có lưu lượng cố định, gọi `/metrics` hai lần rồi xác nhận bộ đếm nghiệp vụ không tăng nếu giữa hai lần chỉ có request `/health` và `/metrics`. Task 2 xác minh endpoint trên đủ bảy ứng dụng qua Prometheus.

## 2. Thêm Prometheus và xác minh đủ bảy job

- [x] Tạo cấu hình với `scrape_interval: 15s` và dùng đường dẫn mặc định `/metrics` của Prometheus. Mỗi dòng bên dưới là một job riêng.

| Job | Target |
|---|---|
| `api-gateway` | `api-gateway:8000` |
| `user-service` | `user-service:8001` |
| `membership-service` | `membership-service:8002` |
| `class-service` | `class-service:8003` |
| `booking-service` | `booking-service:8004` |
| `billing-service` | `billing-service:8005` |
| `attendance-service` | `attendance-service:8006` |

- [x] Thêm container Prometheus vào Compose. Mount cấu hình chỉ đọc tại `/etc/prometheus/prometheus.yml`, tạo volume `prometheus-data` tại `/prometheus` và ánh xạ `127.0.0.1:9090:9090`.
- [x] Nếu chưa có `gym-models/.env`, sao chép từ `gym-models/.env.example` để Compose nạp được cấu hình Billing. Chạy `docker compose config -q`, `docker compose run --rm --no-deps --entrypoint promtool prometheus check config /etc/prometheus/prometheus.yml` và `docker compose up -d --build`.
- [x] Mở `http://127.0.0.1:9090/targets` hoặc gọi API `/api/v1/targets`. Xác nhận đủ bảy target mang đúng tên job và đều `UP`. Tạo một số request qua Gateway để xác nhận `http_requests_total` xuất hiện cho Gateway và service đích.

## 3. Tự nạp dashboard Grafana

- [x] Thêm container Grafana vào Compose, dùng volume `grafana-data` tại `/var/lib/grafana`, mount provisioning và dashboard JSON chỉ đọc. Ánh xạ `127.0.0.1:3000:3000`. Nạp mật khẩu quản trị từ biến môi trường cục bộ.
- [x] Khai báo nguồn dữ liệu mặc định tên `Prometheus`, UID `gym-prometheus`, loại `prometheus`, URL `http://prometheus:9090`. Khai báo dashboard provider kiểu `file` trỏ đến thư mục chứa JSON trong container.
- [x] Tạo dashboard **Gym Services Overview**, UID `gym-services`. Biến lọc `job` lấy giá trị từ metric `up`, hỗ trợ chọn tất cả và làm mặc định. Hiển thị bốn panel theo truy vấn và đơn vị sau.

| Panel | Truy vấn và cách hiển thị |
|---|---|
| Trạng thái service | `up{job=~"$job"}`, ánh xạ `1` thành UP và `0` thành DOWN. |
| Request/giây | `sum by (job) (rate(http_request_duration_highr_seconds_count{job=~"$job"}[5m]))`, đơn vị request/giây. |
| Tỷ lệ lỗi 5xx | Chia tốc độ tăng của `gym_http_server_errors_total` cho request/giây theo job rồi nhân 100. Khởi tạo bộ đếm lỗi từ lúc ứng dụng chạy để Prometheus ghi nhận giá trị 0 trước khi lỗi đầu tiên xảy ra. Khi tổng tốc độ request bằng 0, hiển thị không có dữ liệu. |
| Độ trễ p95 | `histogram_quantile(0.95, sum by (job, le) (rate(http_request_duration_highr_seconds_bucket{job=~"$job"}[5m])))`. Dùng histogram có các ngưỡng nhỏ hơn 100 ms để phân biệt độ trễ của các request nhanh. |

- [x] Xác nhận trang `http://127.0.0.1:3000/d/gym-services/gym-services-overview` trả HTTP 200. Kiểm tra qua API Grafana rằng dashboard đã được provision, bộ lọc trả bảy service và truy vấn theo một service chỉ trả chuỗi dữ liệu tương ứng. Gửi request liên tiếp qua ít nhất hai chu kỳ thu thập. Xác nhận panel request và p95 có dữ liệu, panel tỷ lệ lỗi hiển thị 0% khi có traffic thành công.
- [x] Khởi động lại Grafana và kiểm tra dashboard vẫn tự nạp. Kiểm tra khung thời gian trước khi có lưu lượng để xác nhận tỷ lệ lỗi và p95 biểu thị trạng thái thiếu mẫu rõ ràng.

## 4. Nghiệm thu và ghi lại kịch bản demo

- [x] Dùng một project Compose kiểm tra với dữ liệu mẫu. Đăng nhập và gọi `GET /api/gym-classes` qua Gateway, xác nhận API trả `200` và Grafana hiển thị lưu lượng ở Gateway và Class service.
- [x] Dừng `class-service` trong project kiểm tra. Lặp lại request đã xác thực để xác nhận Gateway trả `503`, chờ Prometheus ghi nhận `up{job="class-service"} = 0` và thấy tỷ lệ lỗi Gateway tăng. Khởi động lại Class service và đợi cả `up = 1` lẫn API trả `200`.
- [x] Chạy lại test từng service, Gateway và `gym-models/test_e2e_system.py` trong môi trường tách biệt hoặc sau khi giải phóng cổng 8000–8006. Dùng giá trị cấu hình VNPay giả lập cho test Billing.
- [x] Cập nhật README với cách tạo `.env`, địa chỉ Prometheus và Grafana, thông tin về bảy job, bốn panel và các bước demo. Chạy lại từ cấu hình sạch để bảo đảm người chấm có thể mở dashboard ngay sau khi Compose khởi chạy và Prometheus hoàn tất chu kỳ thu thập đầu tiên.

## Kết quả triển khai

- 44 kiểm thử service và Gateway cùng 11 kiểm thử E2E chạy qua. Test Billing dùng thông tin VNPay giả lập.
- Promtool xác nhận cấu hình hợp lệ. Prometheus thu thập thành công cả 7 target, Grafana tự nạp nguồn dữ liệu và dashboard với bốn panel. Các truy vấn qua Grafana trả dữ liệu của Gateway và Class service sau khi có lưu lượng.
- Trên project Compose kiểm tra, Gateway trả HTTP 200, 503 rồi 200 khi Class service hoạt động, dừng rồi phục hồi. Metric `up` của Class service ghi nhận 1, 0 rồi 1. Tỷ lệ lỗi 5xx của Gateway tăng trong thời gian Class service dừng.
- Dashboard vẫn được provision sau khi Grafana khởi động lại. Việc nghiệm thu Grafana dùng HTTP và API truy vấn, cùng dữ liệu thật từ các container cục bộ.
