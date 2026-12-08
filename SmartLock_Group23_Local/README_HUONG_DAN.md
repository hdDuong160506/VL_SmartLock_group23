# SMART LOCK NHÓM 23 — CHẠY LOCAL, WEBSITE CHỈ BẰNG NODE-RED

## 0. Đã đọc file mẫu của bạn
`ESP32-Gui-GPT-Web.zip` là **project học ESP32 + ThingSpeak**, không phải firmware Smart Lock. Không sửa hoặc xóa project mẫu. Tui tạo project **SmartLock** RIÊNG theo cùng bố cục `src/main.cpp`, `platformio.ini`, `diagram.json`, `wokwi.toml`.

## 1. Giải nén
Cấu trúc:
```
SmartLock_Group23_Local/
  firmware/
    src/main.cpp            # ESP32: MQTT, SG90, Reed, ACK, heartbeat, LWT
    platformio.ini          # ESP32 Arduino + thư viện
    diagram.json            # ESP32 GPIO25 servo, GPIO26 Reed (slide switch)
    wokwi.toml              # .pio/build/esp32 firmware.bin + firmware.elf
    .gitignore
  node-red/
    SmartLock_Dashboard2_Local.json   # FILE DUY NHẤT cần import
    dashboard_ui_template.vue         # Bản tách ra để Codex chỉnh dễ
    function_command.js, function_telemetry.js, function_init.js
  tests/check_dashboard.js
  README_HUONG_DAN.md
```

**Không mở `esp32-thingspeak-wokwi` khi chạy Smart Lock.**

## 2. Mở ESP32 local (VS Code + PlatformIO + Wokwi)
1. VS Code → **File > Open Folder** → chọn **`SmartLock_Group23_Local/firmware`**, tức thư mục CÓ file `platformio.ini`.
2. VS Code cần có **PlatformIO IDE** và **Wokwi Simulator**. Wokwi VS Code có thể yêu cầu license.
3. Mở `src/main.cpp`: Wi-Fi Wokwi là `Wokwi-GUEST`, mật khẩu trống. Không dùng ThingSpeak hoặc API key. Broker là `test.mosquitto.org:1883`.
4. Nhấn **PlatformIO: Build** (nút dấu ✓ bên dưới), hoặc trong PlatformIO terminal chạy `pio run`. Lần đầu cần tải các package và thư viện, có thể chậm.
5. **Khi Build SUCCESS**, kiểm tra file `firmware/.pio/build/esp32/firmware.bin` và `.elf` có tồn tại.
6. Ctrl+Shift+P → **Wokwi: Start Simulator**. Wokwi đọc `wokwi.toml` trỏ đến hai file build.
7. Terminal dự kiến có `WiFi connected`, `MQTT connected`, `ESP32 ONLINE published`, `Heartbeat sent`, và JSON `lock_state`.
8. **Sửa `main.cpp` xong phải Build lại**, sau đó Stop/Start Wokwi để chạy firmware mới.

Lưu ý: Đừng chạy **đồng thời** mô phỏng Wokwi web cũ và Wokwi local với cùng topic/ESP32; sẽ gây tranh chấp trạng thái MQTT. Mỗi phiên Wokwi/Node-RED nên chỉ có một ESP32 đang phát trên prefix này.

## 3. Chạy Node-RED và import giao diện
1. Chạy `node-red` như bạn vẫn làm; mở `http://127.0.0.1:1880`.
2. **Sao lưu:** Node-RED ☰ → Export → All flows → Download. Không xóa W05 cũ.
3. Menu ☰ → Manage palette → Install → đảm bảo đã cài **`@flowfuse/node-red-dashboard`** (Dashboard 2.0; KHÔNG phải `node-red-dashboard` đời cũ).
4. Menu ☰ → Import → **Select a file** → chọn **`node-red/SmartLock_Dashboard2_Local.json`** → nhập thành **new flow**.
5. Kiểm tra broker của MQTT In và MQTT Out là `test.mosquitto.org:1883`; MQTT In sử dụng topic `smartlock/group23/duong2026/demo/+`.
6. Nhấn **Deploy**, rồi mở trang web: **http://127.0.0.1:1880/smartlock-local/panel**.
7. Lưu ý: Dashboard mới có luồng ACK/timeout **riêng**, không đụng `pendingRequests` của W05 cũ. Flow W05 cũ có thể báo `Unknown or duplicate ACK` đối với lệnh do web mới gửi; đây là do hai luồng đang nghe một topic, không nhất thiết là lỗi firmware. Không import file nhiều lần.

## 4. Test lần lượt
- **T1**: Bật Wokwi local → Serial MQTT connected + ONLINE + Heartbeat; Dashboard chuyển ONLINE sau khi nhận `ALIVE`.
- **T2**: Gạt slide switch **trái** (tiếp điểm Reed GPIO26–GND) → cửa `CLOSED`; gạt **phải** → `OPEN`. Dashboard cập nhật.
- **T3**: Khi ONLINE → nút **MỞ KHÓA** → servo target 90° và `ACK_MATCHED` trong 8 giây nếu MQTT kịp phản hồi.
- **T4**: Khi cửa `CLOSED` → nút **KHÓA CỬA** → servo target 0°, ACK_MATCHED; nếu cửa `OPEN` nút LOCK bị khóa (guard tại Node-RED Dashboard).
- **T5**: Stop Wokwi → chờ mất `ALIVE` tối đa 60 giây tính từ nhịp cuối (hoặc LWT OFFLINE sớm hơn) → Dashboard báo OFFLINE và vô hiệu hóa nút gửi lệnh.
- **T6**: Start Wokwi → đợi `ALIVE` mới và trạng thái Reed gửi lại, thử UNLOCK sau reconnect.

## 5. Giao thức KHỚP W05
MQTT prefix: `smartlock/group23/duong2026/demo/`
- `cmd` (Node-RED → ESP32): JSON `{"command":"UNLOCK","request_id":"web-...","source":"node-red"}`.
- `status` (ESP32 → Node-RED): ACK JSON `{"type":"ack","command":"UNLOCK","request_id":"web-...","source":"esp32","status":"ACCEPTED","servo_target_angle":90}`.
- `lock_state`: `type=lock_state, event=MQTT_CONNECTED|DOOR_CHANGED|COMMAND_ACCEPTED, door_state=OPEN|CLOSED, servo_target_angle=0|90, servo_position=NOT_MEASURED, bolt_state=UNKNOWN`.
- `availability`: `ONLINE` hoặc `OFFLINE` (MQTT LWT, retained).
- `heartbeat`: `ALIVE` mỗi 5 giây theo đồng hồ mô phỏng, watchdog Node-RED 60 giây.
- ACK timeout: 8000 ms **đồng hồ máy tính Node-RED**, kiểm tra hạn ngay khi nhận ACK và trong tick 1s.

## 6. Khác gì so với file mẫu ThingSpeak
| Dòng | ESP32 học ThingSpeak | SmartLock local mới |
|---|---|---|
| Firmware | `src/main.cpp` gửi nhiệt độ giả lập lên ThingSpeak | `src/main.cpp` MQTT LOCK/UNLOCK + Reed + SG90 |
| Libraries | `ThingSpeak@2.1.1` | `PubSubClient`, `ArduinoJson 7`, `ESP32Servo` |
| Wokwi | ESP32 + terminal | ESP32 + SG90 GPIO25 + slide switch GPIO26 |
| Dashboard | Không có | Node-RED Dashboard 2.0, không Flask |
| Local Build | Build → Simulator | Giữ nguyên workflow này |

## 7. Những thứ CHƯA có
Chưa Supabase, đăng nhập phân quyền, RFID thật, cảm biến rung/PIR, camera/AI (tạm gác), xác nhận chốt vật lý. Lịch sử chỉ giữ **30 sự kiện trong RAM**. Reed Switch chỉ đo cửa, servo target chỉ là góc lệnh, không phải vị trí chốt. 

## 8. Sự cố thường gặp
- **`main.c`/`unknown type name 'class'`**: code C++ phải để trong `src/main.cpp`, không phải `.c`.
- **PlatformIO Build FAIL**: cần log dòng `Error` đầu tiên (không chỉ cuối log). Nếu `pio` không tìm thấy lệnh trong PowerShell, chọn **PlatformIO: Build** trong VS Code.
- **Wokwi không chạy vì `firmware.bin` không tìm thấy**: phải build trước và mở đúng thư mục `firmware` (nơi có `wokwi.toml`).
- **Web 404**: Dashboard 2.0 đã cài chưa, đã Deploy chưa? Link là `/smartlock-local/panel` chứ không phải `/dashboard`.
- **Web luôn OFFLINE**: kiểm tra Wokwi đang chạy, MQTT broker connected, topic `.../heartbeat` và Serial `Heartbeat sent`.
- **Bấm UNLOCK thấy TIMEOUT**: Wokwi giả lập quá chậm, mạng MQTT bị ngắt, hoặc topic/ACK khác schema. Không nới timeout trước khi kiểm tra nguyên nhân.
- **W05 Debug cũ báo ACK trùng**: do flow Dashboard riêng phát lệnh; tắt Debug cũ khi demo hoặc hợp nhất logic sau.
- **Nút LOCK mờ**: Reed phải là `CLOSED` và ESP32 ONLINE.

## 9. An toàn
**CHỈ mô phỏng Wokwi / servo không gắn cơ cấu cửa.** `test.mosquitto.org` công khai không phù hợp điều khiển khóa thật, code mẫu chưa có xác thực MQTT hoặc người dùng Dashboard. Khi dùng khóa thật cần broker riêng có TLS/xác thực, quyền người dùng, kiểm tra lệnh trên ESP32 và liên động cơ khí.
