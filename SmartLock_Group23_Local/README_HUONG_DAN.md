# SMART LOCK NHÓM 23 — PHẦN CỨNG ESP32 THẬT & NODE-RED DASHBOARD 2.0

Tải đúng bản dùng ESP32 thật từ nhánh `Merge`. Trong terminal, chạy các lệnh dưới đây để vào thư mục dự án.

```powershell
git clone --branch Merge https://github.com/hdDuong160506/VL_SmartLock_group23.git
cd VL_SmartLock_group23/SmartLock_Group23_Local
```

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

1. Nếu máy chưa có Node-RED, cài Node.js LTS rồi chạy `npm install -g node-red`. [Hướng dẫn Node-RED trên Windows](https://nodered.org/docs/getting-started/windows)
2. Chạy `node-red` và mở trình chỉnh sửa tại `http://127.0.0.1:1880`.
3. Vào **Menu → Manage palette → Install** và cài `@flowfuse/node-red-dashboard`. [Hướng dẫn cài Dashboard 2.0](https://dashboard.flowfuse.com/getting-started.html#installation)
4. Vào **Menu → Import → Select a file** và chọn [flow SmartLock](node-red/SmartLock_Dashboard2_Local.json). Nếu đã có bản SmartLock cũ, sao lưu flow trước rồi thay bằng bản cập nhật. Khi kiểm thử, chỉ dùng một flow gửi lệnh đến ESP32 này.
5. Kiểm tra broker và các topic theo mục 6. Nhấn **Deploy** rồi chọn **Dashboard 2.0 → Open Dashboard** và mở trang SmartLock.
6. Với Dashboard tạo mới, trang nằm ở `http://127.0.0.1:1880/smartlock-local/panel`. Nếu trang dùng chung Dashboard có đường dẫn gốc `/dashboard`, mở `http://127.0.0.1:1880/dashboard/panel`. Lấy đường dẫn gốc đang dùng từ nút **Open Dashboard**.

## 6. Hợp đồng MQTT & quy tắc an toàn trên Dashboard

- Broker mặc định (demo bàn học): `test.mosquitto.org:1883`, thiết bị: `esp32_door_01`.
- `smartlock/hoc_duong/esp32_door_01/telemetry` (ESP32 → Node-RED): JSON chứa `device_id`, `lock_state` (`locked`/`unlocked`), `door_state` (`closed`/`open`), `source`, `uptime_sec`. ESP32 gửi định kỳ mỗi 30 giây (`heartbeat`) và khi đổi trạng thái.
- `smartlock/hoc_duong/esp32_door_01/events` (ESP32 → Node-RED): sự kiện `forced_entry`, `tamper_vibration`, `rfid_authorized`, `rfid_denied`, `lock_rejected_door_open`, `unlock_rejected_door_open`.
- `smartlock/hoc_duong/esp32_door_01/command` (Node-RED → ESP32): `{"action":"lock"}` hoặc `{"action":"unlock"}`.
- **Guard trên Dashboard**:
  - Chỉ tính ONLINE khi nhận telemetry live hợp lệ (không nhận gói retained cũ); Watchdog chuyển OFFLINE sau **60 giây** mất telemetry.
  - Cả hai nút **LOCK** và **UNLOCK** chỉ mở khóa thao tác khi ESP32 ONLINE và Reed xác nhận cửa **`CLOSED`**.
  - Mỗi lệnh có cửa sổ chờ phản hồi **8 giây**; hiển thị kết quả đối chiếu (`ESP32 báo ĐÃ KHÓA` / `ESP32 báo ĐÃ MỞ KHÓA`) hoặc sự kiện từ chối (`TỪ CHỐI · ...`).

## 7. Quy trình kiểm thử trên mạch thật

Chạy theo thứ tự sau trên mạch demo để bàn. Mở Dashboard và Serial Monitor song song. Deploy flow trước khi cấp nguồn cho ESP32. Nếu ESP32 đã chạy trước Node-RED, đợi gói telemetry mới, thường trong khoảng 30 giây.

| Bước | Thao tác | Kết quả mong đợi |
|---|---|---|
| **T1 — Kết nối** | Đặt nam châm sát Reed để mô phỏng cửa đóng, rồi cấp nguồn cho ESP32. | Serial báo Wi-Fi và MQTT đã kết nối. Dashboard hiện **ESP32 THẬT ONLINE** và cửa **ĐÃ ĐÓNG**. |
| **T2 — Web mở khóa** | Khi cửa đóng, bấm **MỞ KHÓA** rồi xác nhận hộp thoại. | Servo nhận góc mục tiêu **90°**, LED xanh sáng khoảng **2,5 giây**, web hiện `ESP32 báo ĐÃ MỞ KHÓA` trong cửa sổ phản hồi **8 giây**. |
| **T3 — Chặn khi cửa mở** | Sau T2, đưa nam châm ra xa Reed. | Web hiện cửa **ĐANG MỞ**. Cả hai nút bị vô hiệu hóa. Khi đưa nam châm lại gần, web báo **ĐÃ ĐÓNG** và các nút dùng được lại. |
| **T4 — Web khóa cửa** | Khi cửa đóng, bấm **KHÓA CỬA** và xác nhận. | Servo nhận góc mục tiêu **0°** và web hiện `ESP32 báo ĐÃ KHÓA`. |
| **T5 — Cảnh báo cửa** | Ngay sau T4, đưa nam châm ra xa Reed trên mạch demo. Sau khi kiểm tra, đưa nam châm lại gần. | Serial và nhật ký web có sự kiện `forced_entry`. Web cập nhật cửa **ĐANG MỞ**, LED đỏ và buzzer báo động. |
| **T6 — RFID** | Với cửa đóng, quét thẻ có UID đã cấu hình trong `VALID_UID`, rồi quét một thẻ khác. | Thẻ hợp lệ tạo `rfid_authorized` và đảo trạng thái chốt. Thẻ khác tạo `rfid_denied`, bật cảnh báo và giữ trạng thái chốt. |
| **T7 — Cảm biến rung** | Đợi vài giây sau khi servo dừng hẳn rồi tác động nhẹ vào cảm biến SW-420. | Nhật ký có `tamper_vibration`, LED đỏ sáng và buzzer kêu. |
| **T8 — Offline và khởi động lại** | Tắt nguồn ESP32, giữ Node-RED đang chạy. Sau khi web báo offline, đóng Reed và cấp nguồn lại. Đợi web báo **ONLINE** và cửa **ĐÃ ĐÓNG** rồi thử **MỞ KHÓA**. | Khoảng **60–61 giây từ telemetry cuối**, web báo **OFFLINE**, cửa về **CHƯA RÕ** và hai nút bị khóa. Sau khi bo khởi động và gửi telemetry mới, web báo **ONLINE** và mở khóa được khi cửa đóng. |
| **T9 — Phục hồi Wi-Fi** | Giữ ESP32 có nguồn, tắt rồi bật lại Wi-Fi mà bo đang dùng. | Kiểm tra bo có tự kết nối lại MQTT và web có nhận trạng thái mới. Nếu phải reset bo, đánh dấu **FAIL** và lưu log Serial lúc mất và có lại Wi-Fi. |

Ghi **PASS / FAIL** cho từng bước. Nếu web hiện `CHƯA NHẬN PHẢN HỒI`, đối chiếu thời điểm bấm với Serial để kiểm tra ESP32 có nhận lệnh. Dòng `ESP32 báo` là trạng thái thiết bị gửi về. Ô chốt giữ `UNKNOWN` vì mạch chưa đo vị trí vật lý của chốt.

### Kiểm thử tự động

Từ thư mục `SmartLock_Group23_Local`, chạy:

```powershell
node tests/check_dashboard.js
```

Kết quả mong đợi bắt đầu bằng `PASS`. Test này chạy logic của flow cục bộ, gồm khóa lệnh khi cửa mở, telemetry cũ, phản hồi đến trễ và watchdog. Các bước T1–T9 dùng để kiểm tra phần cứng và kết nối thực tế.

## 8. Lưu ý an toàn (Bench Demo)

Cấu hình mặc định trong repo sử dụng MQTT broker công khai `test.mosquitto.org` (không TLS, không xác thực) **chỉ phục vụ demo bàn học (bench demo)**. Không sử dụng cấu hình này cho khóa cửa thật ngoài thực tế khi chưa triển khai broker riêng có TLS/xác thực, phân quyền người dùng và cơ cấu xác nhận chốt vật lý.
