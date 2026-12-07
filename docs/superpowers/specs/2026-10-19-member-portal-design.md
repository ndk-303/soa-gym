# Member Portal

Tài liệu này tóm tắt giao diện hội viên hiện tại. Mã nguồn frontend là nguồn
chi tiết cho hành vi; hướng dẫn chạy hệ thống và VNPay nằm tại
[`gym-models/README.md`](../../../gym-models/README.md).

## Điều hướng và hồ sơ hội viên

`frontend/src/App.jsx` và `components/Sidebar.jsx` chọn giao diện theo vai trò:
admin có các màn hình quản lý, trainer có portal riêng, các tài khoản còn lại
dùng portal hội viên với bốn mục: **Tổng quan**, **Gói tập**, **Lớp học** và
**Lịch sử giao dịch**. Việc ẩn mục điều hướng không thay thế kiểm soát truy cập
phía server.

`utils/memberSession.js` tìm hồ sơ bằng `user_id` trong danh sách hội viên;
nếu chưa có thì tạo hồ sơ mặc định chưa có gói. Khi tải hoặc tạo thất bại,
hàm trả về hồ sơ dự phòng có ID bằng ID tài khoản; đây không phải xác nhận
rằng bản ghi hội viên tương ứng tồn tại trong backend.

## Các màn hình

Các component nằm trong `frontend/src/pages/member/`:

- `MemberDashboard.jsx` tải gói, điểm danh và hóa đơn, lọc dữ liệu theo hội
  viên và hiển thị thống kê, ngày còn lại, ngày hết hạn và lịch điểm danh
  (`AttendanceCalendar.jsx`). Hội viên có thể check-in và check-out; check-in
  trên giao diện yêu cầu hồ sơ đang hoạt động và gói chưa hết hạn.
  Ngày hết hạn được frontend ước tính từ ngày tạo hóa đơn đã thanh toán có ID
  lớn nhất cộng thời hạn gói hiện tại; nếu không có ngày hóa đơn hợp lệ thì
  dùng thời điểm hiện tại. Đây không phải ngày kích hoạt được backend xác nhận.
- `MemberPlansPage.jsx` hiển thị các gói đang hoạt động. Sau khi xác nhận đăng
  ký, frontend gọi `vnpayApi.register` và chuyển sang URL thanh toán VNPay;
  không tự đánh dấu hóa đơn đã thanh toán hay kích hoạt gói ngay.
- `MemberClassesPage.jsx` có danh sách lớp, ca tập và tab đặt chỗ của hội viên.
  Frontend gọi API tạo đặt chỗ với trạng thái `confirmed` và xóa đặt chỗ khi
  hủy. Số chỗ đã dùng được tính từ các booking không ở trạng thái `cancelled`,
  thay vì dựa vào trường `current_bookings` của ca tập.
- `MemberHistoryPage.jsx` lọc hóa đơn theo hội viên, cho thanh toán số tiền còn
  nợ qua VNPay và thử kích hoạt lại gói khi cần. Luồng thanh toán, cấu hình và
  xử lý kích hoạt lại được mô tả trong README backend.

Dashboard và các màn hình lớp học, lịch sử hiện lọc dữ liệu theo hội viên ở
frontend; không xem bộ lọc giao diện này là cơ chế bảo mật dữ liệu.
