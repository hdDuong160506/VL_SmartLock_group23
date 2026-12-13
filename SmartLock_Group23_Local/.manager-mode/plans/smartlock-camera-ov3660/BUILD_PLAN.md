# Build Plan — SmartLock Group 23 · Trang Camera OV3660 trong menu Dashboard

**ID:** `smartlock-camera-ov3660`  
**Revision:** 5  
**Approval:** APPROVED  
**Goal:** Thêm mục Camera vào menu điều hướng của web SmartLock. Bấm Camera để mở trang riêng và phát video OV3660 ngay khi đã lưu địa chỉ luồng.

## Tiến độ

- Widget MJPEG từ task 02 đã qua Delivery Gate, ba bài test của Harness và kiểm tra luồng mẫu trong Chrome. Có sẵn thao tác xem, dừng, thử lại và lưu địa chỉ.
- Bản Node-RED đã lưu dùng cùng ID trang Smart Lock nhưng đặt trang dưới Dashboard /dashboard. Flow gốc trong dự án khai báo /smartlock-local. Trang Camera cần dùng chung Dashboard với trang khóa ở cả hai cách cài.
- Chưa nghiệm thu trang Camera riêng với ESP32-CAM thật.

## Thay đổi cần triển khai

- Thêm trang Camera có đường dẫn con /camera vào cùng Dashboard với trang khóa. Menu hiện tại dẫn tới /dashboard/camera trên máy người dùng và /smartlock-local/camera khi import vào bản cài mới theo flow của dự án.
- Chuyển widget hiện có sang trang Camera. Lần đầu nhập URL luồng và lưu. Từ lần sau, bấm Camera để tự phát từ địa chỉ đã lưu. Khi camera đổi IP, nhập địa chỉ mới ngay tại trang Camera. Nếu camera mất kết nối, hiển thị lỗi và cho phép thử lại.
- Rời trang Camera thì đóng kết nối video. Giữ các nút Dừng và Thử lại. Tái sử dụng flow Camera hiện có và tránh tạo trùng tài nguyên khi cập nhật bản đã import.
- Giữ trang điều khiển khóa và W12 ở trang hiện tại. Dùng trực tiếp nguồn MJPEG của ESP32-CAM chạy CameraWebServer.

## Kiểm tra

- Có thể chuẩn bị luồng MJPEG mẫu và dựng bản sao Node-RED độc lập với công việc sửa widget.
- Sau task 03, mở trang khóa rồi bấm mục Camera trong menu. Xác nhận vào đúng URL, tự phát khi đã lưu địa chỉ, không kết nối trước khi mở trang, ngắt khi quay về trang khóa và phát lại khi mở trang Camera lần nữa. Kiểm tra đổi URL, mất kết nối và thử lại. Chạy lại test dashboard khóa và W12.
- Nghiệm thu mạch thật sau khi test mẫu đạt và laptop cùng mạng với ESP32-CAM. Dùng hotspot đã thử ổn định, lấy IP hiện tại từ Serial Monitor.
## Kết quả kiểm tra điều hướng

Chrome hiển thị video khi mở Camera từ menu, nhưng kết nối MJPEG còn chạy sau khi bấm quay về trang khóa. Phiên bản Dashboard hiện tại không hỗ trợ hook beforeUnmount trong ui-template. Task 04 dùng lifecycle mà Dashboard hỗ trợ và giữ tham chiếu ảnh để đóng luồng cả khi phần tử đã rời DOM. Phạm vi vẫn là file flow Camera của kế hoạch v3.
## Chẩn đoán luồng OV3660 thật và bước ổn định phiên xem

- Tại 192.168.1.9 trên Wi-Fi hiện tại, đo MJPEG trực tiếp ngoài Dashboard. Hai lần ở chất lượng JPEG 10 ngừng nhận khung mới sau khoảng 3–7 giây và quá thời gian đọc. Kiểm tra độc lập với curl cũng tái hiện việc ngừng truyền. Giảm tải JPEG bằng cách thử chỉ số 16 và 22 không giải quyết trên mạng này. Đã trả camera về chỉ số 10.
- Sau khi luồng ngắt, /status và /capture vẫn trả HTTP 200. Khi lấy ảnh lặp trong 50 giây, có 44 trên 49 ảnh JPEG hợp lệ, 5 lần hết thời gian chờ, khoảng trống dài nhất 5,87 giây. Chưa tách được nguyên nhân thấp hơn giữa kết nối Wi-Fi khi có tải, firmware phát HTTP và camera. Khi có thể, so sánh với hotspot điện thoại từng ổn định và log Serial tại lúc ngắt.
- Dashboard cần theo dõi khung JPEG mới sau lúc kết nối. Khi gián đoạn, giữ ảnh cuối và báo đang nối lại. Sau lỗi lặp lại, chuyển tạm sang ảnh cập nhật định kỳ từ /capture, với nhãn phù hợp. Nếu cả hai nguồn gián đoạn, hiển thị ảnh cuối và trạng thái ảnh đã cũ. Không mở đồng thời hai luồng tới camera. Giữ chức năng dừng khi rời trang và tự phát khi quay lại.
- Kiểm tra trước bằng luồng mẫu ngừng gửi giữa chừng, ngắt kết nối thật và hồi phục. Sau đó đo ít nhất 2 phút trên ESP32-CAM ở Wi-Fi hiện tại hoặc hotspot, báo riêng số lần ngắt và hồi phục. Phạm vi sửa chỉ gồm flow Camera của Dashboard, dùng nguyên các endpoint hiện có của firmware.

| Task | Work | Depends on | Status |
|---|---|---|---|
| `02-dashboard-camera` | Thêm nhóm Camera và widget MJPEG vào Dashboard SmartLock, với URL cấu hình được và nút điều khiển xem | — | **PASS** |
| `03-camera-page-autoplay` | Đưa Camera vào menu SmartLock và tự phát khi mở trang Camera | 02-dashboard-camera | **PASS** |
| `04-camera-navigation-cleanup` | Ngắt luồng MJPEG khi rời Camera bằng lifecycle Node-RED Dashboard hỗ trợ | 03-camera-page-autoplay | **PASS** |
| `05-camera-stream-recovery` | Theo dõi khung hình và tự phục hồi phiên xem Camera | 04-camera-navigation-cleanup | **PASS** |

**Progress:** 4/4 tasks PASS.

## Instructions
This is a generated view. Edit the draft JSON and use `plan revise` for scope changes. Do not edit this Markdown to approve work.
A plan approval does NOT grant tool execution permissions.
