# Build Plan — SmartLock Group 23 · Nhận diện OV3660 và mở khóa qua ESP32

**ID:** `smartlock-face-unlock`  
**Revision:** 2  
**Approval:** APPROVED  
**Goal:** Tích hợp OV3660 → W12 → Node-RED → ESP32 → servo. Khi nhận diện ổn định đúng người có quyền mở cửa, Node-RED gửi UNLOCK qua bộ kiểm tra lệnh hiện có và hiển thị phản hồi từ ESP32.

## Hiện trạng

- CameraWebServer trên OV3660 có /capture. Dashboard Camera đã xem được camera thật và có chế độ ảnh dự phòng. Lượt đo thực tế cho thấy /stream có lúc ngừng gửi, còn /capture vẫn lấy được từng JPEG và cũng có lúc timeout.
- W12 đã có đăng ký, mô hình LBPH, nhận diện từ ảnh/webcam và face_event phục vụ hiển thị. 14 test Python và các test Node-RED đã pass. Bộ mô hình ở đường dẫn mặc định và độ chính xác của ảnh OV3660 chưa xác minh trên người dùng thật.
- Flow dự án đã có giao thức UNLOCK và phản hồi của mạch thật. Node-RED đang chạy trên máy còn dùng flow khóa cũ và chưa có flow W12. Cần kiểm tra mạch servo thật của người làm chung nhận lệnh bằng tay và gửi phản hồi trước khi bật tự mở.
- W12 demo và flow dự án đang cấu hình broker test.mosquitto.org:1883. Sự kiện MQTT công khai chỉ dùng để quan sát. Dùng broker riêng có xác thực và quyền topic cho nhánh mở khóa và mạch ESP32 thật. Cấu hình xác thực nằm ngoài repo.

## Triển khai

1. Thêm nguồn OV3660 đọc ảnh mới từ /capture vào W12. Dùng cùng pipeline ảnh BGR, Haar và LBPH. Giới hạn thời gian đọc, yêu cầu ảnh hợp lệ và ngắt chuỗi nhận diện khi camera mất kết nối. Giữ CLI ảnh/webcam đang dùng. Ưu tiên thu lại mẫu bằng chính OV3660 ở góc lắp thực tế để đo người đúng và người lạ.
2. Tạo bộ quyết định mở khóa trong Node-RED, mặc định tắt tự mở. Chỉ xét sự kiện mới từ nguồn OV3660 đã cấu hình, một khuôn mặt, người nằm trong danh sách được mở và kết quả khớp qua nhiều khung mới liên tiếp. Bỏ qua ảnh lẻ, dữ liệu demo/test, sự kiện MQTT retained/cũ/trùng, người lạ, nhiều mặt và lỗi camera. Mỗi lượt nhận diện chỉ gửi một lệnh, đợi người rời khung trước khi nhận lượt mới và có thời gian chờ giữa các lệnh. Nếu mất telemetry, Reed chưa CLOSED hoặc đang chờ lệnh, áp dụng cùng guard của nút mở khóa.
3. Nối nguồn nhận diện tin cậy với guard UNLOCK hiện có trên flow mạch thật. Phân quyền MQTT để Python chỉ gửi sự kiện khuôn mặt và Node-RED mới gửi command. Dùng telemetry để hiển thị lệnh được chấp nhận, từ chối hoặc hết thời gian chờ. Giữ giao diện Camera, các lệnh web và luồng telemetry của người làm chung. Cập nhật README cách cài, đăng ký và test.

## Phụ thuộc và nghiệm thu

- Task 01 (nguồn OV3660) và task 02 (bộ quyết định) có thể thiết kế và test độc lập. Harness chạy Worker tuần tự. Task 03 phụ thuộc cả hai task và tái sử dụng guard UNLOCK.
- Test tự động bằng dữ liệu giả và broker thử nghiệm cục bộ. Kiểm tra kết quả đúng/người lạ, mất camera giữa chuỗi, dữ liệu bị trùng hoặc cũ, Reed OPEN, mạch offline, trạng thái đang chờ và lệnh tay trước/sau khi tích hợp.
- Sau khi các test đạt, nghiệm thu với ESP32-CAM và servo thật trên bàn. Xác nhận phản hồi ESP32 và quan sát servo thực sự quay. Kiểm tra kết quả mô hình với người thật và khả năng nhận nhầm ảnh. LBPH hiện có chỉ đánh giá độ khớp, nên tách rõ mức demo khỏi việc dùng làm cơ chế duy nhất để bảo vệ cửa thật. Không chỉnh logic telemetry của người làm chung nếu chưa có yêu cầu riêng.

## Cập nhật sau khi kiểm tra nguồn OV3660

- Code W12 đã giải mã ảnh 320×240 từ camera thật. Ba bài test nguồn và 14 test W12 đều đạt. Harness chưa xác nhận task 01 do hợp đồng bàn giao và các file chuẩn bị do Codex ghi trùng lúc Worker đang chạy. Không sử dụng trạng thái PASS cho những lượt đó.
- Bài test bổ sung phát hiện khi HTTP đóng kết nối sau mỗi ảnh và gửi ảnh từng đoạn, thời gian đọc có thể vượt giới hạn. Bổ sung đúng bài kiểm tra timeout này và chạy lại Delivery Gate cho phần đọc camera. Phạm vi các luồng còn lại giữ theo kế hoạch v1.
- Bài test của task 02 cho thấy bộ quyết định đang dùng tên kết quả MATCH, còn Python phát RECOGNIZED. Sửa đúng hợp đồng W12 và chạy lại bài test cũ trước khi nối servo.

| Task | Work | Depends on | Status |
|---|---|---|---|
| `01b-ov3660-source-verification` | Hoàn tất nguồn OV3660 và xác minh thời hạn đọc ảnh | — | **PASS** |
| `02-face-unlock-policy` | Kiểm tra quyền và chống phát lặp lệnh mở khóa | — | **PASS** |
| `03-face-unlock-integration` | Nối W12 với luồng mạch thật và phản hồi ESP32 | 01b-ov3660-source-verification, 02-face-unlock-policy | **PASS** |

**Progress:** 3/3 tasks PASS.

## Instructions
This is a generated view. Edit the draft JSON and use `plan revise` for scope changes. Do not edit this Markdown to approve work.
A plan approval does NOT grant tool execution permissions.
