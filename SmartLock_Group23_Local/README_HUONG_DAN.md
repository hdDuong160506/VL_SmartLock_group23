# SMART LOCK NHÓM 23 — PHẦN CỨNG ESP32 THẬT & NODE-RED DASHBOARD 2.0

## 1. Cấu trúc dự án
```
SmartLock_Group23_Local/
  firmware/
    src/main.cpp                       # ESP32 Dev Module: MQTT, SG90, RFID RC522, Reed, SW-420, Buzzer, LED
    include/wifi_secrets.example.h     # Mẫu cấu hình Wi-Fi local (sao chép thành wifi_secrets.h)
    platformio.ini                     # Môi trường esp32dev, 115200 baud, thư viện PlatformIO
    .gitignore                         # Bỏ qua .pio/, .vscode/, include/wifi_secrets.h
  node-red/
    SmartLock_Dashboard2_Local.json    # File flow Node-RED Dashboard 2.0 duy nhất cần import
    dashboard_ui_template.vue          # Giao diện Vue tách riêng (đồng bộ với JSON)
    function_init.js, function_command.js, function_telemetry.js
  README_HUONG_DAN.md
  README_SIEU_NGAN.txt
```

## 2. Sơ đồ nối chân phần cứng (ESP32 Dev Module)
| Linh kiện | Chân ESP32 | Ghi chú |
|---|---|---|
| Servo SG90 (chốt khóa) | `GPIO 13` | `0°` = khóa chốt, `90°` = mở chốt |
| Buzzer | `GPIO 25` | Bíp xác nhận / cảnh báo (non-blocking) |
| Cảm biến rung SW-420 | `GPIO 26` | `INPUT`, cảnh báo rung `HIGH` |
| Công tắc từ Reed | `GPIO 27` | `INPUT_PULLUP`: `LOW` = cửa `closed`, `HIGH` = cửa `open` |
| LED xanh | `GPIO 32` | Sáng 2.5 giây khi mở chốt thành công |
| LED đỏ | `GPIO 33` | Sáng 2.5 giây khi cảnh báo rung / thẻ sai / từ chối thao tác |
| RFID RC522 (`SS/SDA`) | `GPIO 5` | Giao tiếp SPI mặc định (`SCK=18`, `MOSI=23`, `MISO=19`) |
| RFID RC522 (`RST`) | `GPIO 22` | Reset module RC522 |

- Tốc độ Serial Monitor: **`115200` baud**.

## 3. Cấu hình Wi-Fi local (không commit mật khẩu)
1. Sao chép file `firmware/include/wifi_secrets.example.h` thành **`firmware/include/wifi_secrets.h`**.
2. Điền `WIFI_SSID` và `WIFI_PASSWORD` trong `firmware/include/wifi_secrets.h`.
3. File `firmware/include/wifi_secrets.h` đã được `firmware/.gitignore` bỏ qua để không đẩy thông tin Wi-Fi lên Git.
4. Nếu chưa tạo `wifi_secrets.h` hoặc để trống `WIFI_SSID`, firmware vẫn biên dịch bình thường; khi chạy ESP32 sẽ bỏ qua kết nối Wi-Fi, in thông báo hướng dẫn qua Serial (`115200`) và hoạt động ở chế độ Offline (RFID, Reed, SW-420, Buzzer, LED và lệnh test Serial `1`/`2`/`0`).

## 4. Build và nạp firmware bằng PlatformIO (VS Code)
1. Mở VS Code → **File > Open Folder** → chọn **`SmartLock_Group23_Local/firmware`** (thư mục chứa `platformio.ini`).
2. Đảm bảo đã cài extension **PlatformIO IDE** và cắm bo mạch **ESP32 Dev Module** qua cáp USB.
3. Chạy **PlatformIO: Build** (nút ✓ hoặc lệnh `pio run`). Các thư viện `PubSubClient`, `ArduinoJson`, `ESP32Servo`, `miguelbalboa/MFRC522` sẽ tự động tải về.
4. Chạy **PlatformIO: Upload** (nút → hoặc `pio run -t upload`) để nạp lên ESP32 thật.
5. Mở **PlatformIO: Serial Monitor** ở tốc độ **`115200` baud** để kiểm tra log `Wi-Fi OK!`, `[MQTT] Da ket noi Broker!` và các gói `[MQTT -> Telemetry]`.

## 5. Chạy Node-RED và mở Dashboard 2.0
1. Khởi động `node-red` và mở trình duyệt tại `http://127.0.0.1:1880`.
2. Menu ☰ → **Manage palette** → **Install** → đảm bảo đã cài **`@flowfuse/node-red-dashboard`** (Dashboard 2.0).
3. Menu ☰ → **Import** → **Select a file** → chọn **`node-red/SmartLock_Dashboard2_Local.json`** → nhập thành **new flow**.
4. Kiểm tra cấu hình MQTT broker là `test.mosquitto.org:1883`, MQTT In lắng nghe `smartlock/hoc_duong/esp32_door_01/+`, và MQTT Out gửi tới topic động từ function command.
5. Nhấn **Deploy**, sau đó mở Dashboard tại: **http://127.0.0.1:1880/smartlock-local/panel**.

## 6. Hợp đồng MQTT & quy tắc an toàn trên Dashboard
- Broker mặc định (demo bàn học): `test.mosquitto.org:1883`, thiết bị: `esp32_door_01`.
- `smartlock/hoc_duong/esp32_door_01/telemetry` (ESP32 → Node-RED): JSON chứa `device_id`, `lock_state` (`locked`/`unlocked`), `door_state` (`closed`/`open`), `source`, `uptime_sec`. ESP32 gửi định kỳ mỗi 30 giây (`heartbeat`) và khi đổi trạng thái.
- `smartlock/hoc_duong/esp32_door_01/events` (ESP32 → Node-RED): sự kiện `forced_entry`, `tamper_vibration`, `rfid_authorized`, `rfid_denied`, `lock_rejected_door_open`, `unlock_rejected_door_open`.
- `smartlock/hoc_duong/esp32_door_01/command` (Node-RED → ESP32): `{"action":"lock"}` hoặc `{"action":"unlock"}`.
- **Guard trên Dashboard**:
  - Chỉ tính ONLINE khi nhận telemetry live hợp lệ (không nhận gói retained cũ); Watchdog chuyển OFFLINE sau **60 giây** mất telemetry.
  - Cả hai nút **LOCK** và **UNLOCK** chỉ mở khóa thao tác khi ESP32 ONLINE và Reed xác nhận cửa **`CLOSED`**.
  - Mỗi lệnh có cửa sổ chờ phản hồi **8 giây**; hiển thị kết quả đối chiếu (`ESP32 báo ĐÃ KHÓA` / `ESP32 báo ĐÃ MỞ KHÓA`) hoặc sự kiện từ chối (`TỪ CHỐI · ...`).

## 7. Lưu ý an toàn (Bench Demo)
Cấu hình mặc định trong repo sử dụng MQTT broker công khai `test.mosquitto.org` (không TLS, không xác thực) **chỉ phục vụ demo bàn học (bench demo)**. Không sử dụng cấu hình này cho khóa cửa thật ngoài thực tế khi chưa triển khai broker riêng có TLS/xác thực, phân quyền người dùng và cơ cấu xác nhận chốt vật lý.
