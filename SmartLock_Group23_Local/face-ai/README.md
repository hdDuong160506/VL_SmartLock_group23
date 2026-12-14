# W12 · Nhận diện khuôn mặt SmartLock nhóm 23

W12 đọc webcam laptop hoặc tập tin ảnh, dùng Haar Cascade để phát hiện khuôn mặt và dùng OpenCV LBPH để so khớp với bộ ảnh đã đăng ký. CLI in JSON. Khi bật MQTT, Node-RED Dashboard 2.0 hiển thị sự kiện trên trang điều khiển SmartLock hiện có. Mọi sự kiện W12 có `door_action: "NONE"`.

## 1. Cài đặt trên Windows

Chạy PowerShell từ thư mục gốc workspace, nơi có `firmware`, `node-red` và `face-ai`. Nếu VS Code mở terminal trong `firmware`, chạy `Set-Location ..` trước.

```powershell
python -m venv .\face-ai\.venv
$W12Python = ".\face-ai\.venv\Scripts\python.exe"
& $W12Python -m pip install -r .\face-ai\requirements.txt
& $W12Python -B .\face-ai\src\main.py --help
```

W12 dùng `opencv-contrib-python` để có module `cv2.face`. Dùng virtual environment riêng cho W12 vì các gói OpenCV Python đều dùng chung namespace `cv2`.

## 2. Đăng ký và huấn luyện

Chỉ thêm ảnh khi người tham gia đồng ý cho lưu và xử lý khuôn mặt cục bộ. Dùng mã như `user01`; tên hiển thị và ảnh đã cắt được lưu trên máy. Mỗi người cần ít nhất 3 ảnh hợp lệ, mỗi ảnh chứa đúng một khuôn mặt. Lấy ảnh với góc nhẹ và ánh sáng khác nhau, giữ lại ảnh riêng để kiểm tra nhận diện.

Thay các đường dẫn ví dụ bằng ảnh đã có, hoặc dùng lệnh webcam ở khối kế tiếp.

```powershell
& $W12Python -B .\face-ai\src\main.py enroll user01 --name "Người tham gia 01" --consent --image ".\anh1.jpg" --image ".\anh2.jpg" --image ".\anh3.jpg"
```

```powershell
& $W12Python -B .\face-ai\src\main.py enroll user01 --name "Người tham gia 01" --consent --webcam 0 --samples 10
```

Lệnh webcam mở cửa sổ **W12 Webcam Enrollment**. Đặt một người trong khung, nhìn dòng trạng thái nhận diện rồi bấm **Space** hoặc **Enter** trong cửa sổ để bắt đầu. Giữ mặt trong khung và đổi nhẹ góc mặt khi bộ đếm **Captured** tăng. Bấm **Esc**, **Q** hoặc đóng cửa sổ để hủy lượt hiện tại. Khi đã thu đủ mẫu, cửa sổ tự đóng và CLI báo số ảnh đã lưu.

`0` là chỉ số webcam mặc định trên nhiều máy. Thử `1` nếu máy có nhiều camera. Mặc định bạn có 30 giây để canh mặt và thêm 30 giây để thu mẫu. Có thể tăng cả hai khoảng bằng `--max-wait 60`. Dùng `--no-preview` khi chạy tự động từ script.

```powershell
& $W12Python -B .\face-ai\src\main.py list
& $W12Python -B .\face-ai\src\main.py train
& $W12Python -B .\face-ai\src\main.py recognize --image ".\anh-kiem-tra.jpg" --threshold 65
```

Ảnh đã cắt và danh sách người tham gia nằm trong `face-ai/dataset/`. Mô hình và ánh xạ nhãn nằm trong `face-ai/models/`. Git bỏ qua hai thư mục này và môi trường `.venv/`. Có thể truyền `--data-root "D:\DuLieu\SmartLockW12"` cho từng lệnh để dùng thư mục riêng, với cùng đường dẫn cho cả đăng ký, huấn luyện và nhận diện.

`distance` là khoảng cách LBPH. Số nhỏ hơn thường khớp tốt hơn. Với một mặt, kết quả là `RECOGNIZED` khi khoảng cách nằm trong ngưỡng và ánh xạ được tới người đã đăng ký, hoặc `UNKNOWN` nếu vượt ngưỡng. `65` là điểm bắt đầu. Đo trên ảnh kiểm tra của người đã đăng ký và người ngoài bộ huấn luyện, rồi chọn ngưỡng theo sai dương và sai âm quan sát được.

Khi một người rút lại đồng ý, xóa mã của họ rồi huấn luyện lại với những người còn đăng ký. Lệnh xóa cũng vô hiệu hóa mô hình cũ.

```powershell
& $W12Python -B .\face-ai\src\main.py delete user01 --yes
& $W12Python -B .\face-ai\src\main.py train
```

## 3. MQTT và Dashboard 2.0

1. Khởi động Node-RED có palette `@flowfuse/node-red-dashboard`. Nếu chưa có Dashboard SmartLock chính, import `node-red/SmartLock_Dashboard2_Local.json` trước.
2. Import thêm [SmartLock_Face_W12.json](../node-red/SmartLock_Face_W12.json) đúng một lần. Tab W12 dùng broker MQTT và nhóm “Smart Lock Local UI” của Dashboard chính. Nếu bản Node-RED của bạn đã đổi ID các cấu hình, mở hai node MQTT và Dashboard tương ứng để chọn lại broker và nhóm đang dùng.
3. Bấm **Deploy**, sau đó mở Dashboard bằng **Open Dashboard**. Với flow nguyên bản, trang là `http://127.0.0.1:1880/smartlock-local/panel`. Dùng địa chỉ mà Node-RED hiện tại cung cấp nếu bạn đã đổi đường dẫn hoặc port.
4. Với broker mặc định của dự án, chạy hai lệnh bên dưới. Lệnh đầu in JSON tại máy. Lệnh thứ hai gửi mẫu `NO_FACE`. Trên Dashboard, xem mục W12 và dòng mới trong lịch sử sự kiện.

```powershell
& $W12Python -B .\face-ai\src\main.py mqtt-test --dry-run
& $W12Python -B .\face-ai\src\main.py mqtt-test --broker test.mosquitto.org --port 1883
```

Khi MQTT đã thông, chạy nhận diện một ảnh hoặc mở webcam liên tục.

```powershell
& $W12Python -B .\face-ai\src\main.py recognize --image ".\anh-kiem-tra.jpg" --threshold 65 --mqtt --broker test.mosquitto.org --port 1883
& $W12Python -B .\face-ai\src\main.py recognize --webcam 0 --threshold 65 --mqtt --broker test.mosquitto.org --port 1883
```

`recognize --webcam 0` mở cửa sổ **W12 Webcam Recognition** và hiển thị kết quả, mã người khi nhận ra và khoảng cách LBPH so với ngưỡng. Bấm **Esc**, **Q** hoặc nút **X** trên cửa sổ để dừng. Có thể dùng **Ctrl+C** trong PowerShell. Khi chạy từ script, thêm `--no-preview` để lấy JSON trong terminal. Với `recognize --image`, CLI xử lý một ảnh và in JSON.

Để gửi kết quả tới Dashboard, dùng `--mqtt`. Topic của cả hai chế độ là `smartlock/group23/duong2026/demo/face_event`. Khi chạy webcam với MQTT, W12 gửi heartbeat `face_status` mặc định mỗi 5 giây và gộp các kết quả trùng trong khoảng cấu hình được bằng `--dedup-seconds`. Nếu không nhận sự kiện hoặc heartbeat hợp lệ trong khoảng 15 giây, Dashboard chuyển AI sang offline. Lệnh kiểm thử MQTT và nhận diện một ảnh chỉ chạy một lần, nên xem kết quả trong lịch sử kể cả khi trạng thái trở về offline. Nếu thử broker khác, chỉnh cả broker của flow Node-RED và cặp `--broker` / `--port` của CLI.

MQTT chỉ mang kết quả, mã người, khoảng cách LBPH, ngưỡng, số mặt, thời gian UTC và trạng thái tương ứng; ảnh, mẫu huấn luyện, mô hình LBPH và tên thật lưu ở máy. Dùng mã giả danh khi demo qua broker công khai.

```json
{
  "type": "face_event",
  "source": "webcam",
  "result": "RECOGNIZED",
  "person_id": "user01",
  "distance": 42.5,
  "threshold": 65.0,
  "face_count": 1,
  "timestamp": "2026-12-09T04:00:00Z",
  "door_action": "NONE"
}
```

Kết quả hỗ trợ `RECOGNIZED`, `UNKNOWN`, `NO_FACE`, `MULTIPLE_FACES` và `ERROR`. Với lỗi nguồn ảnh hoặc thiếu mô hình, xem chi tiết ở stderr của CLI. Với MQTT mất kết nối, xem trạng thái broker trên Dashboard và stderr. MQTT chưa sẵn sàng vẫn có thể kiểm tra nhận diện tại terminal.

## 4. Kiểm thử

```powershell
& $W12Python -B -m unittest discover -s .\face-ai\tests -p "test_face_ai*.py" -v
node .\face-ai\tests\test_node_red.js
node .\tests\check_dashboard.js
```

Luồng kiểm tra với laptop có webcam và người tham gia đã đồng ý: đăng ký bằng webcam, huấn luyện, thử người đã đăng ký, thử người ngoài bộ huấn luyện với ngưỡng đã hiệu chỉnh, đi ra khỏi khung hình, đưa hai người vào khung hình, dừng camera hoặc ngắt broker trong phiên thử nghiệm. Đối chiếu JSON trên CLI và lịch sử trên Dashboard. Ngưỡng và độ chính xác cần đo bằng ảnh thật đã có consent.

### Kết quả kiểm thử trên Windows

| Hạng mục | Kết quả |
| --- | --- |
| Đăng ký ảnh, từ chối khi thiếu đồng ý, huấn luyện LBPH, xóa và vô hiệu hóa mô hình | PASS |
| CLI với ảnh tổng hợp · `RECOGNIZED`, `UNKNOWN`, `NO_FACE`, `MULTIPLE_FACES`, thiếu ảnh trả `ERROR` | PASS |
| MQTT qua broker cục bộ · thông điệp đúng 9 trường, `door_action: "NONE"` | PASS |
| Dashboard 2.0 trên Chromium · hiển thị mã nhận diện và lịch sử, nhận sự kiện lỗi | PASS |
| Mô phỏng lỗi đọc webcam, chỉ số webcam không hợp lệ, broker không khả dụng và ngắt broker cục bộ khi đang kết nối | PASS |
| Bộ kiểm tra flow SmartLock hiện tại · heartbeat, Reed, lệnh, ACK, timeout | PASS |
| Mở/ngắt webcam thật, đo độ chính xác với người thật, thử nhận diện W12 từ ESP32-CAM | BLOCKED · chưa chạy trên phần cứng |

Bài thử end-to-end dùng Node-RED và broker trên localhost cùng ảnh tổng hợp, với mô hình đã huấn luyện từ bộ ảnh đó. Broker công khai chưa được dùng trong kiểm thử.

## 5. Nguồn tham khảo và phần triển khai

| Nguồn | Kiểm tra quyền sử dụng và phạm vi áp dụng |
| --- | --- |
| [Hotsunlok ESP32-smart-door-system](https://github.com/Hotsunlok/ESP32-smart-door-system) · [Ví dụ Python](https://github.com/Hotsunlok/ESP32-smart-door-system/blob/main/Full_Python_Face_Recognition_Code.md) | Chưa thấy giấy phép công khai trong repo. W12 áp dụng ý tưởng Webcam → Haar Cascade → LBPH và gọi API OpenCV từ mã tích hợp viết riêng. |
| [modular-home-security](https://github.com/SimpleMindedMoron/modular-home-security) | README nêu MIT nhưng chưa xác minh được tệp giấy phép công khai. Tham khảo cách tách nguồn MJPEG, tiến trình Python và thông điệp MQTT. |
| [Espressif CameraWebServer](https://github.com/espressif/arduino-esp32/tree/master/libraries/ESP32/examples/Camera/CameraWebServer) · [Giấy phép repo LGPL-2.1](https://github.com/espressif/arduino-esp32/blob/master/LICENSE.md) | Tham khảo giao diện HTTP/MJPEG cho giai đoạn ESP32-CAM. W12 trên laptop chưa tích hợp mã của ví dụ. |
| [OpenCV LBPH](https://docs.opencv.org/4.x/df/d25/classcv_1_1face_1_1LBPHFaceRecognizer.html) · [Paho MQTT](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html) | Dùng OpenCV để phát hiện và so khớp khuôn mặt, dùng Paho để kết nối và gửi sự kiện. |

Phần triển khai của W12 gồm giao diện nguồn ảnh, các lệnh đăng ký/huấn luyện/nhận diện, kiểm tra dữ liệu, hợp đồng JSON, phát MQTT và flow hiển thị. Haar và LBPH là thuật toán của OpenCV.

## 6. Tích hợp ESP32-CAM (OV3660) và mở khóa opt-in qua broker LAN riêng

### 6.1. Nguồn ảnh OV3660, đăng ký có đồng ý và huấn luyện mô hình

Mở `CameraWebServer/CameraWebServer.ino` trong Arduino IDE và chọn **AI Thinker ESP32-CAM**. Sao chép `CameraWebServer/wifi_secrets.example.h` thành `CameraWebServer/wifi_secrets.h`, điền Wi-Fi rồi nạp sketch. Git bỏ qua `wifi_secrets.h`. Lấy IP hiện tại từ Serial Monitor để dùng `http://<IP>/capture` trong W12 và `http://<IP>:81/stream` trong Dashboard.


`face-ai` hỗ trợ đọc khung hình tĩnh HTTP `/capture` từ ESP32-CAM OV3660 (chỉ chấp nhận IPv4 LAN riêng RFC1918 hoặc loopback, không chấp nhận redirect/host công khai).

Chạy PowerShell từ thư mục gốc workspace với `$W12Python = ".\face-ai\.venv\Scripts\python.exe"` (thay `192.168.1.50` bằng IP LAN thực tế của ESP32-CAM):

```powershell
# Đăng ký người tham gia có đồng ý từ OV3660 (/capture)
& $W12Python -B .\face-ai\src\main.py enroll user01 --name "Người tham gia 01" --consent --esp32-camera http://192.168.1.50/capture --samples 10

# Kiểm tra danh sách và huấn luyện lại mô hình LBPH cục bộ
& $W12Python -B .\face-ai\src\main.py list
& $W12Python -B .\face-ai\src\main.py train

# Nhận diện cục bộ từ OV3660 (chỉ in JSON ra stdout, chưa nối MQTT)
& $W12Python -B .\face-ai\src\main.py recognize --esp32-camera http://192.168.1.50/capture --camera-id ov3660 --capture-interval 0.8 --threshold 65
```

- **Lưu ý về tab xem trước camera và relay:** Giữ tab Camera preview và relay hiện có độc lập cho các bài test hiện tại. Vì máy chủ HTTP trên ESP32-CAM OV3660 giới hạn số kết nối đồng thời, hãy đóng tab/luồng xem trước camera đồng thời khi chạy bài bench nhận diện OV3660 `/capture` nếu cần tránh nghẽn khung hình.
- **Ghi chú đường truyền OV3660 trên mạch thật:** Wi-Fi ban đầu ở QVGA (320 × 240) chạy ổn khi cảnh đứng yên nhưng có thể trễ khi chuyển động nhanh; hotspot điện thoại 5G phát Wi-Fi **2,4 GHz** giúp đường truyền ổn định hơn. Cho ESP32-CAM và máy chạy Python/Node-RED cùng vào mạng LAN/hotspot riêng rồi cập nhật IP từ Serial Monitor. [Datasheet ESP32 của Espressif](https://documentation.espressif.com/esp32_datasheet_en.pdf)

### 6.2. Phát sự kiện tin cậy `--trusted-mqtt` (opt-in, fail-closed)

Cờ `--trusted-mqtt` của lệnh `recognize` loại trừ lẫn nhau với `--mqtt` (không dùng đồng thời) và chỉ chạy khi đủ tất cả điều kiện:

1. Nguồn ảnh là `--esp32-camera http://<PRIVATE_IPV4>/capture`.
2. `--broker` là địa chỉ **IPv4 LAN riêng (RFC1918) hoặc loopback (`127.0.0.1`)** được chỉ định rõ; từ chối `test.mosquitto.org`, tên miền, IP công khai và không bao giờ fallback về broker công khai.
3. Đọc tài khoản từ biến môi trường `SMARTLOCK_FACE_MQTT_USER` và `SMARTLOCK_FACE_MQTT_PASSWORD` (thiếu hoặc rỗng sẽ dừng lỗi ngay — fail-closed; không truyền mật khẩu qua tham số CLI, không ghi log hay lưu thông tin đăng nhập).
4. Mọi sự kiện xuất lên topic riêng `smartlock/group23/private/face_event` đều đã được lọc qua `public_event`, giữ nguyên `door_action: "NONE"`, kèm `camera_id`, `session_id` (UUID4) và `frame_seq` tăng dần.
5. **Tùy chọn TLS có xác thực chứng chỉ:** Đặt `SMARTLOCK_FACE_MQTT_CA_FILE` trỏ tới tệp chứng chỉ CA (`.crt`/`.pem`); Paho MQTT gọi `tls_set(..., cert_reqs=ssl.CERT_REQUIRED)` với kiểm tra chứng chỉ bật (không tắt xác thực).

```powershell
# Chạy với broker LAN riêng có xác thực (không TLS, cổng 1883)
$env:SMARTLOCK_FACE_MQTT_USER = "face_ai_ov3660"
$env:SMARTLOCK_FACE_MQTT_PASSWORD = "<MAT_KHAU_RIENG_FACE_AI>"
Remove-Item Env:SMARTLOCK_FACE_MQTT_CA_FILE -ErrorAction SilentlyContinue
& $W12Python -B .\face-ai\src\main.py recognize --esp32-camera http://192.168.1.50/capture --camera-id ov3660 --threshold 65 --trusted-mqtt --broker 192.168.1.10 --port 1883

# Chạy với broker LAN riêng bật TLS có xác thực CA (cổng 8883)
$env:SMARTLOCK_FACE_MQTT_CA_FILE = ".\certs\ca.crt"
& $W12Python -B .\face-ai\src\main.py recognize --esp32-camera http://192.168.1.50/capture --camera-id ov3660 --threshold 65 --trusted-mqtt --broker 192.168.1.10 --port 8883
```

Chế độ demo cũ `--mqtt` trên `smartlock/group23/duong2026/demo/face_event` vẫn giữ nguyên và **không nối vào luồng mở khóa**.

### 6.3. Thiết lập broker LAN riêng, phân quyền tài khoản và TLS tùy chọn

Triển khai broker nội bộ (ví dụ Mosquitto trên máy chạy Node-RED trong mạng LAN) với cấu hình tối thiểu sau:

- **Tắt kết nối ẩn danh:** `allow_anonymous false`.
- **Tạo tài khoản riêng biệt cho 3 vai trò** (dùng `mosquitto_passwd`, không dùng chung thông tin đăng nhập):
  1. `face_ai_ov3660` (tiến trình Python OV3660)
  2. `nodered_lock` (Node-RED Dashboard & policy mở khóa)
  3. `esp32_door_01` (ESP32 điều khiển khóa thật)
- **Giới hạn quyền theo topic (`acl_file`):**

```text
# 1. Python Face AI (OV3660): chỉ được publish face_event riêng
user face_ai_ov3660
topic write smartlock/group23/private/face_event

# 2. Node-RED: đọc face_event riêng & telemetry ESP32 thật, chỉ ghi lệnh vào command thật
user nodered_lock
topic read smartlock/group23/private/face_event
topic read smartlock/hoc_duong/esp32_door_01/+
topic write smartlock/hoc_duong/esp32_door_01/command

# 3. ESP32 khóa thật: chỉ đọc command và gửi telemetry/event của chính thiết bị
user esp32_door_01
topic read smartlock/hoc_duong/esp32_door_01/command
topic write smartlock/hoc_duong/esp32_door_01/telemetry
topic write smartlock/hoc_duong/esp32_door_01/event
topic write smartlock/hoc_duong/esp32_door_01/events
```

- **TLS tùy chọn trên broker:** Mở listener `8883` với `cafile`, `certfile`, `keyfile` cấp cho đúng địa chỉ IP LAN của broker (SAN chứa IP LAN), xác thực client bằng user/password + CA server. Trên Python đặt `SMARTLOCK_FACE_MQTT_CA_FILE`; trên Node-RED mở node broker `sl23_private_lock_broker_20261213`, nhập host LAN, port `8883`, bật TLS + tệp CA và nhập tài khoản `nodered_lock` trong tab **Security** (không lưu mật khẩu trong tệp flow JSON).

### 6.4. Trạng thái mặc định tắt, lớp bảo vệ phần cứng và quy trình thử trên bàn (bench test)

- **Mặc định an toàn (tắt mở khóa tự động):**
  - Trong `node-red/SmartLock_Dashboard2_Local.json`, tab chính giữ mặc định `SMARTLOCK_DEVICE=wokwi`, `SMARTLOCK_FACE_AUTO_UNLOCK=false`, `SMARTLOCK_FACE_CAMERA_ID=ov3660`, `SMARTLOCK_FACE_ALLOWED_IDS=""` (rỗng) và `SMARTLOCK_FACE_TRUSTED_TOPIC=smartlock/group23/private/face_event`.
  - Broker riêng `sl23_private_lock_broker_20261213` mặc định trỏ về `127.0.0.1:1883` và không nhúng thông tin đăng nhập.
  - Luồng giám sát `node-red/SmartLock_Face_W12.json` chỉ đọc (không nối tới node gửi lệnh); node tùy chọn `sl23_w12_trusted_mqtt_in_20261213` hiển thị sự kiện `esp32_camera` hợp lệ từ topic riêng, đồng thời giữ tương thích ngược cho giám sát công khai với các nguồn cũ (`image`, `webcam`, `test`).
- **Lớp bảo vệ phần cứng trước khi xuất lệnh mở khóa:**
  1. `sl23_private_face_mqtt_in_20261213` chỉ nghe broker riêng trên topic `smartlock/group23/private/face_event` (`datatype: json`, không xử lý tin retained).
  2. `sl23_face_unlock_policy_20261213` (nhúng nguyên vẹn `node-red/function_face_unlock.js`) chỉ đề xuất `{action:"command", command:"UNLOCK"}` kèm `smartlockOrigin:"face"` khi bật `SMARTLOCK_FACE_AUTO_UNLOCK=true`, khớp topic/camera/allowlist, còn hạn thời gian, `frame_seq` tăng chặt không lặp, đủ **3 khung hình liên tiếp** khớp ngưỡng, hết cooldown 8 giây và đã nhả chốt bằng **2 khung `NO_FACE`** liên tiếp.
  3. `sl23_local_command_20261205` (`node-red/function_command.js`) từ chối mọi đề xuất `smartlockOrigin==="face"` nếu không ở `deviceMode==="real"` hoặc lệnh khác `UNLOCK`, sau đó vẫn bắt buộc kiểm tra ESP32 thật đang online (telemetry trong 60 giây), không có lệnh `pending` chồng và cảm biến Reed đang `CLOSED`; mọi chấp nhận/từ chối đều ghi nguồn `W12 Face AI` trong nhật ký Dashboard.
  4. `sl23_local_command_route_20261213` phân tuyến theo đúng chuỗi `msg.topic`: chỉ topic Wokwi đi ra broker công khai `sl23_local_mqtt_out_20261205`, còn topic thật `smartlock/hoc_duong/esp32_door_01/command` đi ra `sl23_local_real_mqtt_out_20261213` trên broker riêng với `retain: false`. Kết quả thực thi servo tiếp tục đối chiếu qua telemetry/event hiện có của Dashboard.
- **Cảnh báo quan trọng về firmware ESP32 thật (nhánh Merge):**
  - Firmware ESP32 thật hiện có trên nhánh Merge đang **cố định (hardcode) `test.mosquitto.org` và chưa có thông tin đăng nhập broker riêng**.
  - Gói thay đổi này **không chỉnh sửa firmware đó**.
  - Người được ủy quyền phụ trách firmware **phải cấu hình firmware kết nối vào broker LAN riêng có xác thực trước** khi kiểm thử với phần cứng thật; hệ thống **không có fallback mở khóa qua broker công khai**.
- **Quy trình bench test đề xuất (không cần dữ liệu ngoài):**
  1. Chạy bộ kiểm thử cục bộ ở mục 4 (`unittest`, `test_node_red.js`, `check_dashboard.js`) để xác minh logic Python và Node-RED.
  2. Khởi chạy broker cục bộ tại `127.0.0.1` với `allow_anonymous false` và 3 tài khoản ACL; cập nhật cấu hình broker `sl23_private_lock_broker_20261213` trong Node-RED và Deploy.
  3. Giữ nguyên cấu hình mặc định (`SMARTLOCK_DEVICE=wokwi`, `SMARTLOCK_FACE_AUTO_UNLOCK=false`): xác nhận sự kiện trên topic riêng chỉ hiển thị ở W12 Monitor và **không** tạo lệnh mở khóa.
  4. Chuyển tab chính sang `SMARTLOCK_DEVICE=real`, `SMARTLOCK_FACE_AUTO_UNLOCK=true`, điền `SMARTLOCK_FACE_ALLOWED_IDS=user01` và dùng servo tháo rời khỏi cơ cấu cửa trên bàn (chỉ sau khi firmware ESP32 thật đã được cấu hình sang broker LAN riêng): kiểm tra các trường hợp bị chặn (ESP32 offline, Reed `OPEN`, người lạ `UNKNOWN`, chưa đủ 3 khung liên tiếp) và trường hợp hợp lệ (đủ 3 khung `RECOGNIZED` khi Reed `CLOSED` → ghi log `W12 Face AI đề xuất UNLOCK` → giữ latch không gửi lặp cho tới khi có 2 khung `NO_FACE`).
