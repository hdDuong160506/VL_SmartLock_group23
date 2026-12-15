# W12 · Nhận diện khuôn mặt cục bộ SmartLock Nhóm 23 (OV3660 · Private MQTT · On-Demand)

`face-ai` (W12) thực hiện phát hiện khuôn mặt bằng OpenCV Haar Cascade và so khớp cục bộ bằng OpenCV LBPH, làm việc trực tiếp với ảnh tĩnh HTTP `/capture` của **ESP32-CAM OV3660** (hoặc ảnh/webcam cục bộ để kiểm thử). Trong hệ thống Smart Lock chính thức (**real-only**, không Wokwi, không broker công khai), W12 chạy ở chế độ headless theo yêu cầu (`--on-demand --trusted-mqtt --no-preview`), kết nối vào **broker Mosquitto nội bộ có xác thực và ACL** cùng luồng Node-RED hợp nhất [node-red/SmartLock_Group23.json](../node-red/SmartLock_Group23.json).

Mọi sự kiện `face_event` do W12 phát ra luôn mang `door_action: "NONE"`. W12 **không bao giờ** gửi trực tiếp lệnh khóa tới ESP32; mọi quyết định mở khóa (chỉ khi quản trị viên chủ động bật opt-in) đều đi qua phiên quét 12 giây và chốt lệnh duy nhất trong Node-RED, sau đó chờ xác nhận **ESP32 ACK (`EXECUTED`/`REJECTED`)** trong 8 giây.

---

## 1. Cài đặt trên Windows

Chạy PowerShell từ thư mục gốc của dự án `SmartLock_Group23_Local` (thư mục chứa `firmware`, `node-red`, `face-ai`, `config`, `tests`):

```powershell
python -m venv .\face-ai\.venv
$W12Python = ".\face-ai\.venv\Scripts\python.exe"
& $W12Python -m pip install --upgrade pip
& $W12Python -m pip install -r .\face-ai\requirements.txt
& $W12Python -B .\face-ai\src\main.py --help
```

- `face-ai` dùng `opencv-contrib-python` để có `cv2.face` (LBPH) và `paho-mqtt>=2.1,<3`.
- Luôn dùng môi trường ảo riêng `face-ai/.venv` để tránh xung đột namespace `cv2`.
- Dữ liệu cục bộ nằm trong `face-ai/dataset/` (ảnh khuôn mặt đã cắt + danh bạ cục bộ) và `face-ai/models/` (mô hình LBPH + ánh xạ nhãn). Cả hai thư mục và `.venv/` đều nằm trong [face-ai/.gitignore](.gitignore) — **tuyệt đối không commit dữ liệu sinh trắc học hoặc tên thật người tham gia lên Git**.

---

## 2. Đăng ký (Enroll), huấn luyện (Train) hoặc chuyển mô hình riêng sang server

### 2.1. Đăng ký và huấn luyện trực tiếp từ ESP32-CAM OV3660 cục bộ
Chỉ thu thập mẫu khi người tham gia đồng ý rõ ràng (`--consent`). Dùng mã giả danh dạng ASCII như `user01`. Nguồn `--esp32-camera` chỉ chấp nhận URL `http://<PRIVATE_IPV4>/capture` trong mạng LAN RFC1918 hoặc loopback (từ chối redirect và máy chủ công khai).

```powershell
$W12Python = ".\face-ai\.venv\Scripts\python.exe"

# Đăng ký trực tiếp từ OV3660 (khuyến nghị 10–15 mẫu với góc mặt và ánh sáng nhẹ khác nhau)
& $W12Python -B .\face-ai\src\main.py enroll user01 `
  --name "Người tham gia 01" `
  --consent `
  --esp32-camera http://<CAMERA_LAN_IP>/capture `
  --samples 15

# Kiểm tra danh sách đã đăng ký và huấn luyện mô hình LBPH cục bộ
& $W12Python -B .\face-ai\src\main.py list
& $W12Python -B .\face-ai\src\main.py train
```

Khi cần đăng ký bằng tập tin ảnh hoặc webcam laptop để chẩn đoán cục bộ:
```powershell
& $W12Python -B .\face-ai\src\main.py enroll user01 --name "Người tham gia 01" --consent --image .\anh1.jpg --image .\anh2.jpg --image .\anh3.jpg
& $W12Python -B .\face-ai\src\main.py enroll user01 --name "Người tham gia 01" --consent --webcam 0 --samples 10
```
Khi chạy `--webcam`, cửa sổ **W12 Webcam Enrollment** mở ra để canh 1 khuôn mặt; bấm **Space/Enter** để thu mẫu, **Esc/Q** để hủy (thêm `--no-preview` nếu chạy không giao diện).

### 2.2. Triển khai W12 trên máy chủ riêng (chuyển mô hình/nhãn riêng tư)
Nếu chạy W12 trên một máy chủ Linux/Windows tách biệt với máy tính đã đăng ký:
- Đăng ký và huấn luyện trực tiếp từ OV3660 trên máy cục bộ có màn hình, sau đó chuyển thủ công qua kênh riêng tư (ví dụ USB/SCP nội bộ, **không qua Git**) thư mục `models/` (mô hình LBPH + tệp nhãn) — hoặc cả thư mục dữ liệu chỉ định bằng `--data-root <DUONG_DAN_RIENG>` — sang máy chủ chạy W12.
- Truyền cùng `--data-root <DUONG_DAN_RIENG>` cho cả lệnh `enroll`, `train` và `recognize`.

### 2.3. Rút lại đồng ý & hiệu chỉnh ngưỡng
- `distance` là khoảng cách LBPH (**số càng nhỏ càng khớp**). Kết quả là `RECOGNIZED` khi có đúng 1 khuôn mặt và `distance <= threshold` (mặc định `65`, cần hiệu chỉnh thực tế trên ảnh người đã đăng ký và người ngoài bộ huấn luyện).
- Khi một người rút lại đồng ý, xóa dữ liệu của họ và huấn luyện lại (lệnh `delete` tự vô hiệu hóa mô hình cũ):
  ```powershell
  & $W12Python -B .\face-ai\src\main.py delete user01 --yes
  & $W12Python -B .\face-ai\src\main.py train
  ```

---

## 3. Kiểm tra CLI cục bộ (Preview / Chẩn đoán) so với chạy Server Headless

### 3.1. Chẩn đoán cục bộ (không nối MQTT mở khóa)
Dùng để kiểm tra chất lượng khung hình OV3660, ánh sáng, khoảng cách LBPH trước khi đưa vào vận hành:

```powershell
# Kiểm tra liên tục bằng OV3660 /capture, chỉ in JSON ra stdout (không gửi MQTT)
& $W12Python -B .\face-ai\src\main.py recognize `
  --esp32-camera http://<CAMERA_LAN_IP>/capture `
  --camera-id ov3660 `
  --capture-interval 0.8 `
  --threshold 65

# Kiểm tra một ảnh tĩnh hoặc webcam có cửa sổ preview cục bộ
& $W12Python -B .\face-ai\src\main.py recognize --image .\anh-kiem-tra.jpg --threshold 65
& $W12Python -B .\face-ai\src\main.py recognize --webcam 0 --threshold 65
```
Bấm **Esc**, **Q**, đóng cửa sổ preview hoặc **Ctrl+C** để dừng.

### 3.2. Chế độ vận hành trên server (`--on-demand --trusted-mqtt --no-preview`)
Đây là chế độ **chính thức** kết nối với luồng Node-RED hợp nhất [node-red/SmartLock_Group23.json](../node-red/SmartLock_Group23.json):

```powershell
$W12Python = ".\face-ai\.venv\Scripts\python.exe"
$env:SMARTLOCK_FACE_MQTT_USER = "face_ai_ov3660"
$env:SMARTLOCK_FACE_MQTT_PASSWORD = "<MAT_KHAU_RIENG_FACE_AI>"
Remove-Item Env:SMARTLOCK_FACE_MQTT_CA_FILE -ErrorAction SilentlyContinue

# Broker chạy cùng máy (127.0.0.1) hoặc thay bằng <PRIVATE_LAN_IP> của máy chủ Mosquitto
& $W12Python -B .\face-ai\src\main.py recognize `
  --esp32-camera http://<CAMERA_LAN_IP>/capture `
  --camera-id ov3660 `
  --threshold 65 `
  --trusted-mqtt `
  --on-demand `
  --no-preview `
  --broker 127.0.0.1 `
  --port 1883
```

Tùy chọn TLS có xác thực chứng chỉ CA khi kết nối Mosquitto cổng `8883` trên máy chủ riêng:
```powershell
$env:SMARTLOCK_FACE_MQTT_CA_FILE = ".\certs\ca.crt"
& $W12Python -B .\face-ai\src\main.py recognize `
  --esp32-camera http://<CAMERA_LAN_IP>/capture `
  --camera-id ov3660 `
  --threshold 65 `
  --trusted-mqtt `
  --on-demand `
  --no-preview `
  --broker <PRIVATE_LAN_IP> `
  --port 8883
```

---

## 4. Hợp đồng bảo mật, không chạy nền (No Open Lobby) và luồng Node-RED

### 4.1. Nguyên tắc Fail-Closed của `--trusted-mqtt --on-demand`
1. **Không chạy nền / không open lobby:** Ở chế độ `--on-demand`, W12 đứng chờ nhàn rỗi và chỉ subscribe `smartlock/group23/private/face_scan/request`. Tiến trình **không poll `/capture`** cho tới khi người dùng bấm nút **Nhận diện gương mặt** trên trang `/dashboard/camera`.
2. **Chỉ chấp nhận broker riêng:** `--trusted-mqtt` chỉ nhận IPv4 LAN RFC1918 (`10/8`, `172.16/12`, `192.168/16`) hoặc loopback (`127.0.0.1`); từ chối tên miền, IP công khai và không bao giờ fallback về broker công khai.
3. **Bắt buộc xác thực & ACL tối thiểu:** Đọc `SMARTLOCK_FACE_MQTT_USER` và `SMARTLOCK_FACE_MQTT_PASSWORD` từ biến môi trường (thiếu hoặc rỗng sẽ dừng lỗi ngay). Tài khoản `face_ai_ov3660` chỉ có quyền đọc `face_scan/request` và ghi `face_scan/status` + `face_event` theo [config/mqtt.acl.example](../config/mqtt.acl.example).
4. **Kiểm tra toàn vẹn mô hình:** Nếu mô hình LBPH trên đĩa bị xóa hoặc chỉnh sửa trong lúc chạy, tiến trình phát `MODEL_ERROR` và dừng an toàn.
5. **Chỉ phát dữ liệu đã làm sạch:** Mọi thông điệp `face_event` đều qua `public_event`, luôn có `door_action: "NONE"`, kèm `camera_id`, `session_id` (UUID4), `frame_seq` tăng chặt và `scan_id` (24–32 hex) khớp phiên đang hoạt động; không bao giờ gửi ảnh hay tên thật qua MQTT.

```json
{
  "type": "face_event",
  "timestamp": "2026-12-15T07:00:00Z",
  "source": "esp32_camera",
  "result": "RECOGNIZED",
  "person_id": "user01",
  "distance": 42.5,
  "threshold": 65.0,
  "face_count": 1,
  "door_action": "NONE",
  "camera_id": "ov3660",
  "session_id": "550e8400e29b41d4a716446655440000",
  "frame_seq": 3,
  "scan_id": "0123456789abcdef0123456789abcdef"
}
```

### 4.2. Liên kết với luồng Node-RED hợp nhất (`node-red/SmartLock_Group23.json`)
- **Trang Camera (`/dashboard/camera`):** Hiển thị luồng MJPEG trực tiếp (`:81/stream`) có tự chuyển dự phòng `/capture`, nút **Nhận diện gương mặt**, nút **Hủy** và thanh trạng thái tiếng Việt. Mỗi phiên quét tồn tại tối đa **12 giây**, gắn riêng theo `_client.socketId` của trình duyệt yêu cầu (client khác không thể hủy phiên đang chạy).
- **Tab giám sát Face AI Monitor (chỉ đọc):** Hiển thị trạng thái kết nối, kết quả gần nhất (`RECOGNIZED`, `UNKNOWN`, `NO_FACE`, `MULTIPLE_FACES`, `ERROR`) và lịch sử 30 sự kiện từ `smartlock/group23/private/face_event` (watchdog 15 giây, không có ngõ ra tới lệnh khóa).
- **Chính sách mở khóa opt-in (`sl23_face_unlock_policy_20261213` → `sl23_local_command_20261205`):**
  - Mặc định tắt hoàn toàn: `SMARTLOCK_FACE_AUTO_UNLOCK=false`, `SMARTLOCK_FACE_REQUIRE_SCAN=true`, `SMARTLOCK_FACE_ALLOWED_IDS=""` (xem [config/smartlock.env.example](../config/smartlock.env.example)).
  - Khi quản trị viên chủ động bật `SMARTLOCK_FACE_AUTO_UNLOCK=true` và khai báo `SMARTLOCK_FACE_ALLOWED_IDS`, hệ thống yêu cầu: khớp phiên quét 12 giây còn hạn, khớp `camera_id`, `frame_seq` tăng liên tiếp, đủ **3 khung hình `RECOGNIZED` liên tiếp** đạt ngưỡng, hết cooldown 8 giây và tối đa 1 lần đề xuất mở khóa cho mỗi `scan_id`.
  - Đề xuất `UNLOCK` (`smartlockOrigin: "face"`) phải qua chốt lệnh duy nhất `sl23_local_command_20261205`: kiểm tra ESP32 thật (`esp32_door_01`) đang `ONLINE` với telemetry mới (< 35 giây), không có lệnh `pending`, hết cooldown 750 ms và công tắc từ Reed đang `CLOSED`.
  - **Xác nhận mở khóa bằng ESP32 ACK:** Giao diện Camera chỉ báo mở khóa thành công (`UNLOCK_CONFIRMED`) sau khi nhận đúng gói `smartlock/hoc_duong/esp32_door_01/ack` có `status: "EXECUTED"` khớp `request_id` và `session_id` trong cửa sổ **8 giây** — không coi `RECOGNIZED` hay `telemetry` là đã mở khóa.
- **Lưu ý kết nối đồng thời OV3660:** Máy chủ HTTP trên ESP32-CAM OV3660 có giới hạn tài nguyên Wi-Fi; nếu mạng yếu hoặc chuyển động nhanh gây trễ ở QVGA, dùng hotspot/router Wi-Fi 2,4 GHz ổn định hoặc tạm bấm **Dừng** trên khung xem trước MJPEG trong lúc hiệu chỉnh ngưỡng `/capture`.

> **Cảnh báo:** Cờ kế thừa `--mqtt` (không xác thực) chỉ giữ lại cho kiểm thử đơn vị/chẩn đoán cục bộ với `mqtt-test --dry-run` và **không được dùng cho triển khai vận hành, Wokwi hay broker công khai**.

---

## 5. Kiểm thử độc lập và bằng chứng xác minh

Chạy tất cả lệnh từ thư mục gốc `SmartLock_Group23_Local`:

```powershell
# Kiểm thử Python W12 (enrollment, consent, LBPH, camera source, trusted-mqtt, on-demand)
.\face-ai\.venv\Scripts\python.exe -B -m unittest discover -s .\face-ai\tests -p "test_face_ai*.py" -v

# Kiểm thử cục bộ dry-run không cần mạng
.\face-ai\.venv\Scripts\python.exe -B .\face-ai\src\main.py mqtt-test --dry-run

# Kiểm thử hợp đồng Node-RED, Dashboard, Camera MJPEG và Mosquitto ACL
node .\face-ai\tests\test_node_red.js
node .\tests\check_flow.js
node .\tests\check_dashboard.js
node .\tests\check_camera.js
node .\tests\check_mqtt_acl.js
```

### Tóm tắt bằng chứng xác minh hiện tại
- **Unit & contract tests (`unittest`, `test_node_red.js`, `check_flow.js`, `check_dashboard.js`, `check_camera.js`, `check_mqtt_acl.js`, `check_browser.js`):** **PASS** trên flow hợp nhất chính thức và Mosquitto cục bộ có ACL.
- **Phần cứng ESP32-CAM OV3660 trên LAN riêng:** `/capture` trả 3 ảnh JPEG hợp lệ song song khi `/stream` MJPEG phát 40 khung. Thử tải đồng thời riêng: MJPEG đọc 36 chunk, W12/OpenCV đánh giá 3 khung camera với mô hình OV3660 đã huấn luyện cùng 1 ảnh chụp sự kiện thật `2710 byte` JPEG (3 khung W12 đều trả `NO_FACE`, không lưu ảnh, không phát lệnh MQTT). Trước đó người dùng đã xác minh nhận diện `user01` thành công trên web với 15 mẫu OV3660.
- **Giới hạn chưa kiểm thử phần cứng:** Chưa gắn mạch ESP32 khóa chính (`esp32_door_01`) trong đợt tích hợp này nên chưa thử mở khóa servo vật lý từ Face AI. Việc bật `SMARTLOCK_FACE_AUTO_UNLOCK=true` trên mạch thật chỉ thực hiện sau khi hoàn tất bench test có giám sát theo [README.md](../README.md#7-checklist-demo-theo-từng-giai-đoạn-phased-demo-checklist).

---

## 6. Tài liệu liên quan & nguồn tham khảo

- Hướng dẫn triển khai tổng thể & checklist demo: [README.md](../README.md)
- Giao thức MQTT v1 & mã ACK ESP32: [config/MQTT.md](../config/MQTT.md)
- Cấu hình Mosquitto & ACL: [config/mosquitto.conf.example](../config/mosquitto.conf.example), [config/mqtt.acl.example](../config/mqtt.acl.example)
- Biến môi trường runtime (mặc định tắt): [config/smartlock.env.example](../config/smartlock.env.example)
- Flow Node-RED hợp nhất: [node-red/SmartLock_Group23.json](../node-red/SmartLock_Group23.json)
- Thư viện sử dụng: [OpenCV LBPHFaceRecognizer](https://docs.opencv.org/4.x/df/d25/classcv_1_1face_1_1LBPHFaceRecognizer.html), [Eclipse Paho MQTT Python](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html), [Datasheet ESP32 của Espressif](https://documentation.espressif.com/esp32_datasheet_en.pdf).
