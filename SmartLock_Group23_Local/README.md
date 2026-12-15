# Smart Lock Nhóm 23 — Hệ thống khóa cửa ESP32 thật (MQTT LAN nội bộ · Node-RED · OV3660 · W12 · Supabase · Gmail)

Tài liệu triển khai chính thức cho nhánh chỉ dùng phần cứng thật (**real-only**, không Wokwi, không broker công khai) của dự án **Smart Lock Nhóm 23**. Toàn bộ luồng điều khiển, camera, giám sát nhận diện khuôn mặt, lưu trữ Supabase và cảnh báo email được hợp nhất trong **một tệp flow Node-RED duy nhất** ([node-red/SmartLock_Group23.json](node-red/SmartLock_Group23.json)) với **một chốt kiểm soát lệnh duy nhất** (`sl23_local_command_20261205`).

> **Trạng thái phát hành & phạm vi xác minh:** Bản phát hành sạch hiện ở trạng thái tích hợp chờ nghiệm thu (`staged integration`) và không tự động triển khai lên dịch vụ đang chạy. Toàn bộ 8 kiểm thử Harness trên flow chính thức, kiểm thử C++/PlatformIO, kiểm thử Python W12 và bài thử thực tế camera OV3660 đều đã đạt; **chưa cắm mạch ESP32 khóa chính để thử tác động Servo/RFID/Reed/SW-420 vật lý** trong đợt tích hợp này (xem chi tiết tại [Mục 9](#9-kiểm-thử-độc-lập-và-bằng-chứng-xác-minh)).

---

## 1. Kiến trúc hệ thống

```mermaid
flowchart LR
  subgraph HW["Phần cứng ESP32 thật (esp32_door_01)"]
    RFID["RC522 RFID (SS=5, RST=22)"]
    REED["Reed Switch (GPIO27 INPUT_PULLUP)"]
    SW420["SW-420 Rung (GPIO26)"]
    ACT["Servo GPIO13 · LED 32/33 · Buzzer 25"]
  end

  subgraph CAM["ESP32-CAM OV3660 (LAN riêng)"]
    MJPEG["HTTP :81/stream (MJPEG Live)"]
    CAP["HTTP /capture (JPEG tĩnh)"]
  end

  subgraph BROKER["Mosquitto Private Broker"]
    MQTT["TCP 127.0.0.1:1883 + LAN tùy chọn :1883 · allow_anonymous false · Per-role ACL"]
  end

  subgraph NR["Node-RED (node-red/SmartLock_Group23.json)"]
    ARB["Chốt lệnh duy nhất sl23_local_command_20261205 (Web / RFID / Face)"]
    DASH["Dashboard 2.0 (/panel · /camera · /history)"]
    SCAN["Face Scan Session (12s on-demand)"]
    SBFLOW["Supabase Tab (DB + RFID + Storage)"]
    MAILFLOW["Email Tab W14 (Whitelist + Cooldown)"]
  end

  subgraph AI["W12 Face AI (cùng máy hoặc server LAN riêng)"]
    W12["Python OpenCV LBPH (--on-demand --trusted-mqtt --no-preview)"]
  end

  subgraph CLOUD["Dịch vụ bên ngoài (Opt-in)"]
    SB["Supabase (rfid_cards · access_logs · bucket smartlock-events)"]
    GMAIL["Gmail SMTP (smtp.gmail.com:465 TLS)"]
  end

  RFID --> MQTT
  REED --> MQTT
  SW420 --> MQTT
  MQTT <-->|"v1 availability/telemetry/events/ack + command non-retained"| ARB
  MQTT -->|"command"| ACT

  DASH <-->|"Web LOCK/UNLOCK + Snapshot"| ARB
  DASH <-->|"Nút quét / Hủy (12s)"| SCAN
  SCAN <-->|"private/face_scan/request & status"| MQTT
  MQTT <-->|"private/face_scan/* & face_event"| W12
  W12 -->|"GET /capture"| CAP
  MQTT -->|"private/face_event"| ARB

  MJPEG -->|"Trình duyệt LAN (fallback /capture)"| DASH
  CAP -.->|"Chụp ảnh sự kiện nghiêm trọng (tùy chọn)"| SBFLOW

  MQTT -->|"events / face_event"| SBFLOW
  SBFLOW <-->|"RFID intent + ACK audit"| ARB
  SBFLOW <-->|"HTTPS PostgREST + Private Storage"| SB

  MQTT -->|"events / face_event / telemetry"| MAILFLOW
  SBFLOW -->|"RFID access_denied"| MAILFLOW
  MAILFLOW -->|"BASIC Auth 465 TLS"| GMAIL
```

### Nguyên tắc thiết kế cốt lõi
- **Một nguồn chân lý cho lệnh khóa:** Mọi nguồn (`web`, `rfid`, `face`) đều đi qua duy nhất `sl23_local_command_20261205`. Không node giao diện hay tab phụ nào được publish trực tiếp vào topic `command`.
- **Chỉ dùng MQTT nội bộ có xác thực:** Không dùng `test.mosquitto.org`, không Wokwi, không mật khẩu cứng trong mã nguồn hay JSON flow.
- **Bảo toàn dữ liệu & quyền riêng tư:** Ảnh huấn luyện (`face-ai/dataset/`), mô hình (`face-ai/models/`), tệp bí mật Wi-Fi (`firmware/include/wifi_secrets.h`) và mật khẩu MQTT/SMTP/Supabase đều bị bỏ qua bởi Git. Thư mục `CameraWebServer/` giữ phiên bản đã làm sạch trên `origin/main` (có ví dụ `wifi_secrets.h` tùy chọn) và giữ nguyên bản sketch riêng cục bộ của người dùng ngoài Git.

---

## 2. Sơ đồ chân phần cứng, hành vi khởi động và giới hạn cảm biến

Sơ đồ chân thật đồng bộ trực tiếp với [firmware/src/main.cpp](firmware/src/main.cpp) (kế thừa từ `origin/Merge` `8613cbf`):

| Linh kiện | Chân ESP32 | Chế độ / Tham số | Vai trò & ghi chú |
| --- | --- | --- | --- |
| Servo chốt khóa | `GPIO13` | PWM 50 Hz (`500–2400 µs`) | `0°` = `LOCK` (`locked`), `90°` = `UNLOCK` (`unlocked`) |
| Buzzer | `GPIO25` | `OUTPUT` | Bíp xác nhận (`120 ms`), từ chối RFID (`800 ms`), rung (`1000 ms`), cạy cửa (`2000 ms`) |
| Cảm biến rung SW-420 | `GPIO26` | `INPUT` (`HIGH` kích hoạt) | Che rung sau khi servo quay `1500 ms`; cooldown cảnh báo `3000 ms` |
| Công tắc từ Reed | `GPIO27` | `INPUT_PULLUP` | `LOW` = `closed`, `HIGH` = `open`; chống dội `50 ms` |
| LED Xanh | `GPIO32` | `OUTPUT` | Xung `2,5 giây` khi `UNLOCK` thành công |
| LED Đỏ | `GPIO33` | `OUTPUT` | Xung `2,5 giây` khi từ chối, mở cửa trái phép hoặc rung |
| Đầu đọc RFID RC522 | `SS = GPIO5`, `RST = GPIO22` | SPI (`SCK=18, MISO=19, MOSI=23`) | Gửi UID hex viết hoa lên `events`; **không bypass offline** |

### Phân biệt khởi động (Boot), Reed và Actuator (không có cảm biến chốt riêng)
- **Khi khởi động (`setup()`):** Firmware đọc công tắc từ Reed vật lý (`GPIO27`). Nếu cửa đang đóng (`closed`), servo kéo về `0°` (`locked` mặc định). Nếu cửa đang mở (`open`), servo giữ ở `90°` (`unlocked`) để tránh đẩy chốt khi cánh cửa chưa khép.
- **Trạng thái cửa (`door_state`):** Phản ánh trực tiếp công tắc từ **Reed vật lý** (`closed` / `open`). Cả hai lệnh `LOCK` và `UNLOCK` đều bị **chặn độc lập** ở cả Node-RED và ESP32 nếu Reed không xác nhận `closed`.
- **Trạng thái chốt/servo (`lock_state`, `actuator_target`):** Chỉ phản ánh **góc mục tiêu đã ra lệnh cho servo**, **không có cảm biến vị trí chốt cơ học riêng** (trên Dashboard hiển thị rõ `servoMeasured: "NOT_MEASURED"`, `bolt: "UNKNOWN"`).
- **Không có RFID offline bypass:** Không nhúng danh sách UID trong firmware. Khi mất MQTT, quẹt thẻ sẽ bị từ chối tại chỗ (LED đỏ + còi 800 ms) và xếp hàng sự kiện `rfid_denied_offline` trong RAM (tối đa 10 mục) để gửi bù audit với `"buffered": true`. Server không bao giờ cấp quyền mở khóa cho sự kiện `buffered: true`.

---

## 3. Giao thức MQTT v1, thời gian chờ (Timeout) và cơ chế ACK

Chi tiết đầy đủ schema và mã lỗi xem tại [config/MQTT.md](config/MQTT.md) và [firmware/include/smartlock_protocol.h](firmware/include/smartlock_protocol.h).

| Tham số / Cơ chế | Giá trị chính xác | Hành vi thực thi |
| --- | --- | --- |
| Watchdog telemetry Dashboard | **35 giây** | ESP32 gửi telemetry không retain tối đa mỗi `10 giây`. Quá `35 giây` không có telemetry mới có `uptime_ms` tăng nghiêm ngặt, Dashboard chuyển `OFFLINE`, hủy lệnh chờ và khóa nút điều khiển. (Tab Email có thêm cảnh báo `telemetry_timeout` riêng sau `120 giây`). |
| Cửa sổ ACK & TTL lệnh | **8 giây** | Mọi lệnh trên `.../command` đều **không retain** (`retain: false`), mang `v: 1`, `request_id` (24–32 hex), `session_id` (32 hex phiên hiện tại), `issued_uptime_ms`, `expires_uptime_ms` (TTL `1..8000 ms`, lệch tương lai `<= 1000 ms`). Không tự gửi lại khi quá `8 giây`. |
| Phiên quét Face AI theo yêu cầu | **12 giây** | `SMARTLOCK_FACE_REQUIRE_SCAN=true` luôn hiệu lực. Chỉ cho phép 1 phiên quét mỗi lần, tối đa `12 giây`; cần 3 khung `RECOGNIZED` liên tiếp cùng `person_id` trong allowlist và hết cooldown `8 giây`. |
| Cooldown servo / cảnh báo từ chối | **750 ms** | Chống gửi lệnh chồng (chỉ 1 lệnh `pending` tại một thời điểm) và chống lặp lại trong bộ nhớ replay (24 slot servo, 16 slot deny). |
| Phân quyền nguồn (`source`) | `web` / `rfid` / `face` | `LOCK`: chỉ `web`. `UNLOCK`: `web`, `rfid`, `face`. `DENY`: chỉ `rfid`. |
| Xác nhận kết quả (`ack`) | `EXECUTED` / `REJECTED` | Node-RED chỉ xác nhận kết quả lệnh từ topic `.../ack` (không retain) khớp đồng thời `session_id`, `request_id`, `command`, `source` trong vòng `8 giây` — **không bao giờ suy diễn ACK từ telemetry**. |
| `availability` (retained LWT) | Chỉ báo kết nối broker | LWT báo offline khi rớt kết nối đột ngột; `availability.online = true` không đủ để cho phép gửi lệnh cho tới khi có gói `telemetry` mới cùng `session_id`. |

---

## 4. Cấu hình Broker Mosquitto nội bộ và bảo mật mạng LAN

### 4.1. Localhost (`127.0.0.1`) so với mạng LAN riêng cho ESP32 & W12
Tệp mẫu [config/mosquitto.conf.example](config/mosquitto.conf.example) **mặc định chỉ mở `listener 1883 127.0.0.1`** để an toàn cho Node-RED chạy cùng máy và các bài kiểm thử cục bộ, **không yêu cầu chứng chỉ giả cho localhost** và **không mở cổng điều khiển (WebSockets/control port)**.

Khi nối ESP32 thật (`esp32_door_01`) hoặc chạy W12 trên máy chủ khác trong cùng mạng LAN:
1. Sao chép [config/mosquitto.conf.example](config/mosquitto.conf.example) thành `config/mosquitto.conf` (cục bộ, không commit) và [config/mqtt.acl.example](config/mqtt.acl.example) thành `config/mqtt.acl`.
2. Tạo tệp mật khẩu riêng bằng `mosquitto_passwd` cho đúng 3 vai trò (không dùng chung tài khoản):
   ```powershell
   # Chạy từ thư mục SmartLock_Group23_Local
   mosquitto_passwd -c .\config\mqtt.passwd nodered_lock
   mosquitto_passwd .\config\mqtt.passwd esp32_door_01
   mosquitto_passwd .\config\mqtt.passwd face_ai_ov3660
   ```
3. Bỏ dấu `#` ở listener thứ hai trong `config/mosquitto.conf` và thay `<PRIVATE_LAN_IP>` bằng đúng địa chỉ IPv4 RFC1918 của máy chạy broker (ví dụ `192.168.1.10`):
   ```conf
   per_listener_settings false
   allow_anonymous false
   password_file config/mqtt.passwd
   acl_file config/mqtt.acl

   listener 1883 127.0.0.1
   protocol mqtt

   listener 1883 <PRIVATE_LAN_IP>
   protocol mqtt
   ```
4. Khởi chạy broker:
   ```powershell
   mosquitto -c .\config\mosquitto.conf -v
   ```

### 4.2. Nguyên tắc hạn chế truy cập trên mạng chia sẻ & tùy chọn TLS
- **Cổng `1883` chỉ dùng sau mạng LAN riêng tin cậy** (hotspot riêng hoặc VLAN nội bộ + firewall máy chủ chỉ cho phép đúng thiết bị cần thiết). Không mở cổng `1883` ra Internet và không bật `allow_anonymous true` trên LAN hay công khai.
- **Bảo vệ Node-RED trước khi cho truy cập từ xa/LAN:** Mặc định chạy Node-RED cục bộ (`127.0.0.1:1880`). Nếu cần mở giao diện Dashboard/Editor trong mạng LAN chia sẻ, **bắt buộc cấu hình xác thực (`adminAuth` cho Editor, xác thực/reverse proxy HTTPS cho Dashboard)** và giới hạn địa chỉ nguồn trên tường lửa trước khi cho phép truy cập từ máy khác.
- **Tùy chọn TLS cổng `8883` (tách riêng):** Nếu muốn mã hóa đường truyền giữa Node-RED và tiến trình Python W12 chạy trên máy chủ khác, có thể bật thêm `listener 8883 <PRIVATE_LAN_IP>` với `cafile`/`certfile`/`keyfile` hợp lệ và cấu hình `SMARTLOCK_FACE_MQTT_CA_FILE` cho Python cùng TLS CA trong Node-RED. **Lưu ý:** Firmware ESP32 hiện tại kết nối TCP trên cổng `1883` qua mạng LAN RFC1918 có xác thực user/password + ACL (chưa tích hợp TLS trên ESP32).

---

## 5. Cài đặt môi trường & triển khai từng thành phần

Mọi lệnh bên dưới chạy bằng PowerShell từ thư mục gốc của dự án `SmartLock_Group23_Local` (thư mục chứa `firmware`, `node-red`, `face-ai`, `config`, `supabase`, `tests`).

### 5.1. Cài đặt phụ thuộc Python cho W12 (`face-ai`)
```powershell
Set-Location .\SmartLock_Group23_Local   # bỏ qua nếu terminal đã ở đúng SmartLock_Group23_Local
python -m venv .\face-ai\.venv
$W12Python = ".\face-ai\.venv\Scripts\python.exe"
& $W12Python -m pip install --upgrade pip
& $W12Python -m pip install -r .\face-ai\requirements.txt
& $W12Python -B .\face-ai\src\main.py --help
```
Chi tiết đăng ký khuôn mặt từ OV3660, huấn luyện LBPH và chạy headless `--on-demand --trusted-mqtt --no-preview` xem tại [face-ai/README.md](face-ai/README.md).

### 5.2. Cấu hình và nạp Firmware ESP32 thật (`esp32_door_01`)
1. Sao chép [firmware/include/wifi_secrets.example.h](firmware/include/wifi_secrets.example.h) thành `firmware/include/wifi_secrets.h` (đã được `firmware/.gitignore` bỏ qua).
2. Điền đủ 6 khóa đồng bộ với firmware:
   - `WIFI_SSID` (khác rỗng)
   - `WIFI_PASSWORD`
   - `SMARTLOCK_MQTT_HOST` (bắt buộc IPv4 LAN RFC1918: `10.x.x.x`, `172.16–31.x.x` hoặc `192.168.x.x`)
   - `SMARTLOCK_MQTT_PORT` (mặc định `1883`)
   - `SMARTLOCK_MQTT_USER` (`esp32_door_01`)
   - `SMARTLOCK_MQTT_PASSWORD` (khớp `config/mqtt.passwd`)
3. Biên dịch kiểm tra (có thể biên dịch kể cả khi chưa tạo `wifi_secrets.h`, khi đó firmware chạy offline an toàn):
   ```powershell
   pio run -d .\firmware -e esp32
   ```
   Khi có mạch thật và đã kiểm tra nguồn/chân nối, nạp firmware bằng `pio run -d .\firmware -e esp32 -t upload`.

### 5.2a. Nạp firmware ESP32-CAM OV3660

Mở `CameraWebServer/CameraWebServer.ino` bằng Arduino IDE, chọn **AI Thinker ESP32-CAM** và cổng COM của mạch. Sao chép `CameraWebServer/wifi_secrets.example.h` thành `wifi_secrets.h` trong cùng thư mục, rồi điền Wi-Fi của bạn. Nạp sketch và mở Serial Monitor ở 115200 baud để lấy IP. Kiểm tra `http://<CAMERA_LAN_IP>/capture` và `http://<CAMERA_LAN_IP>:81/stream` trên máy cùng mạng. Dùng IP này cho Dashboard, W12 và cấu hình ảnh sự kiện.

### 5.3. Thiết lập Supabase (dùng lại project hiện có)
- **Không tạo mới project Supabase và không xóa dữ liệu đang có.**
- Dùng lại project **smartlock-group23** tại `https://tssegmotkxjalawwdiem.supabase.co` và bucket riêng tư `smartlock-events` (JPEG, tối đa 1,5 MB).
- Nếu bảng chưa tồn tại, mở SQL Editor của chính project đó và chạy [supabase/schema.sql](supabase/schema.sql) — toàn bộ câu lệnh dùng `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS` và `ON CONFLICT` nên an toàn khi chạy lặp lại, bật RLS và thu hồi quyền `anon`/`authenticated`.
- Đăng ký UID thẻ RFID hợp lệ vào bảng `public.rfid_cards` (`uid` hex viết hoa 8/14/20 ký tự, `enabled = true`).

### 5.4. Import flow Node-RED chính thức & cấu hình biến môi trường
1. Cài đặt palette bắt buộc cho Node-RED:
   - `@flowfuse/node-red-dashboard`
   - `node-red-node-email`
2. Nạp biến môi trường runtime trước khi khởi chạy Node-RED dựa trên [config/smartlock.env.example](config/smartlock.env.example). Tên biến khớp chính xác với flow:
   - Face AI: `SMARTLOCK_FACE_REQUIRE_SCAN=true`, `SMARTLOCK_FACE_AUTO_UNLOCK=false`, `SMARTLOCK_FACE_CAMERA_ID=ov3660`, `SMARTLOCK_FACE_ALLOWED_IDS=`, `SMARTLOCK_FACE_TRUSTED_TOPIC=smartlock/group23/private/face_event`
   - Supabase: `SMARTLOCK_SUPABASE_ENABLED=false`, `SMARTLOCK_SUPABASE_URL`, `SMARTLOCK_SUPABASE_SECRET_KEY`, `SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED=false`, `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED=false`, `SMARTLOCK_SUPABASE_STORAGE_ENABLED=false`, `SMARTLOCK_CAMERA_CAPTURE_URL`
   - Email: `SMARTLOCK_EMAIL_ENABLED=false`, `SMARTLOCK_EMAIL_TO`
   Để dựng một phiên Node-RED thử riêng và giữ bản đã chạy, cài Node.js và Node-RED trước. Từ thư mục dự án, tạo userDir riêng, sao chép file cấu hình mẫu và điền các giá trị cục bộ.

   ```powershell
   npm install -g node-red   # chỉ chạy nếu máy chưa có Node-RED
   $nrDir = Join-Path $env:LOCALAPPDATA 'SmartLock-Group23\node-red-main'
   New-Item -ItemType Directory -Path $nrDir -Force | Out-Null
   Copy-Item .\node-red\package.json (Join-Path $nrDir 'package.json')
   npm install --prefix $nrDir
   if (!(Test-Path .\config\smartlock.env)) { Copy-Item .\config\smartlock.env.example .\config\smartlock.env }
   # Sửa config\smartlock.env trước khi chạy các dòng lấy biến môi trường.
   foreach ($line in Get-Content .\config\smartlock.env) {
       if ($line -match '^(SMARTLOCK_[A-Z0-9_]+)=(.*)$') {
           [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
       }
   }
   node-red --userDir $nrDir --define uiHost=127.0.0.1
   ```

3. Mở Node-RED Editor và **chỉ import duy nhất tệp** [node-red/SmartLock_Group23.json](node-red/SmartLock_Group23.json) (không import các tệp flow cũ tách rời hay flow Wokwi).
4. **Cấu hình tài khoản MQTT trong Node-RED:** Mở node cấu hình broker `Smart Lock private LAN` (`sl23_private_lock_broker_20261213`), giữ `127.0.0.1:1883` (hoặc IP LAN riêng nếu broker đặt máy khác), sang tab **Security** nhập `Username: nodered_lock` và mật khẩu tương ứng trong `config/mqtt.passwd`. Không dán mật khẩu vào tệp JSON.
5. **Cấu hình Gmail SMTP trong Node-RED:** Mở node `Gmail SMTP – SmartLock` (`sl23_email_send`) trên tab `SmartLock Email Alerts (W14)`, xác nhận `Server: smtp.gmail.com`, `Port: 465`, `Auth: BASIC`, bật **TLS/SSL** (`secure: true`, `tls: true`), nhập địa chỉ Gmail gửi và **Google App Password** (16 ký tự, yêu cầu bật 2FA trên tài khoản Google). Đặt `SMARTLOCK_EMAIL_TO` là 1 địa chỉ người nhận duy nhất.
6. Bấm **Deploy** và truy cập Dashboard 2.0:
   - Trang điều khiển chính + Face AI Monitor: `http://127.0.0.1:1880/dashboard/panel`
   - Trang Camera OV3660 + nút quét gương mặt 12 giây: `http://127.0.0.1:1880/dashboard/camera`
   - Trang lịch sử từ Supabase (50 bản ghi mới nhất, chỉ hiển thị 4 ký tự cuối UID): `http://127.0.0.1:1880/dashboard/history`

---

## 6. Chạy W12 Face AI ở chế độ vận hành (`--on-demand`)

Sau khi đã đăng ký có đồng ý (`enroll ... --consent`) và huấn luyện (`train`) trực tiếp từ OV3660 cục bộ (hoặc chép bộ `models/` + nhãn riêng tư đã huấn luyện sang server chạy W12):

```powershell
$W12Python = ".\face-ai\.venv\Scripts\python.exe"
$env:SMARTLOCK_FACE_MQTT_USER = "face_ai_ov3660"
$env:SMARTLOCK_FACE_MQTT_PASSWORD = "<MAT_KHAU_FACE_AI>"

# Chạy headless trên máy chủ cùng broker (127.0.0.1) hoặc thay bằng <PRIVATE_LAN_IP> của broker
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

Trong chế độ này, W12 đứng chờ nhàn rỗi trên `smartlock/group23/private/face_scan/request` (không poll `/capture` liên tục), chỉ gọi `/capture` khi người dùng bấm nút **Nhận diện gương mặt** trên trang `/dashboard/camera` (tối đa `12 giây`).

---

## 7. Checklist demo theo từng giai đoạn (Phased Demo Checklist)

Thực hiện lần lượt từng giai đoạn; chỉ chuyển sang giai đoạn sau khi giai đoạn trước đạt yêu cầu.

### Giai đoạn 1 — Camera trực tiếp & nhận diện W12 (chưa tác động khóa)
- [ ] Giữ tất cả cờ an toàn ở mặc định: `SMARTLOCK_FACE_AUTO_UNLOCK=false`, `SMARTLOCK_FACE_REQUIRE_SCAN=true`, `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED=false`.
- [ ] Mở `/dashboard/camera`, nhập `http://<CAMERA_LAN_IP>:81/stream` và bấm **Lưu và xem**; kiểm tra luồng MJPEG hiển thị mượt (và tự chuyển dự phòng `/capture` khi luồng gián đoạn).
- [ ] Chạy W12 `--on-demand --trusted-mqtt --no-preview` với mô hình đã huấn luyện từ OV3660.
- [ ] Bấm **Nhận diện gương mặt** với người đã đăng ký (`user01`): xác nhận hiển thị `RECOGNIZED` (mở khóa tự động đang tắt), không gửi lệnh MQTT `command`.
- [ ] Thử các tình huống biên: người lạ (`UNKNOWN`), rời khỏi khung hình (`NO_FACE`), hai người (`MULTIPLE_FACES`), bấm **Hủy**, và để hết `12 giây` (`TIMEOUT`).

### Giai đoạn 2 — Kích hoạt & kiểm tra Supabase + Gmail (Prime Cloud & Alerts)
- [ ] Đặt `SMARTLOCK_SUPABASE_ENABLED=true`, `SMARTLOCK_SUPABASE_URL`, `SMARTLOCK_SUPABASE_SECRET_KEY`, `SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED=true`, (tùy chọn `SMARTLOCK_SUPABASE_STORAGE_ENABLED=true` kèm `SMARTLOCK_CAMERA_CAPTURE_URL=http://<CAMERA_LAN_IP>/capture`).
- [ ] Đặt `SMARTLOCK_EMAIL_ENABLED=true` và `SMARTLOCK_EMAIL_TO=<email_nguoi_nhan>` sau khi đã điền Gmail App Password trong node `sl23_email_send`.
- [ ] Mở `/dashboard/history`, bấm **Tải lịch sử** xác nhận đọc 50 bản ghi mới nhất từ project Supabase hiện có (không lộ secret key, UID chỉ hiện `****` + 4 ký tự cuối).
- [ ] Kiểm tra log sự kiện và email cảnh báo khi có sự kiện bất thường (`forced_entry`, `tamper_vibration`, `access_denied`, 3 khung `UNKNOWN` liên tiếp); xác nhận giới hạn chống spam (cooldown theo loại sự kiện và tối đa 10 email/giờ).

### Giai đoạn 3 — Thử mạch ESP32 thật trên bàn có giám sát (Supervised Bench Only)
- [ ] **Chỉ thử servo khi có người giám sát trực tiếp** (khuyến nghị tháo rời servo khỏi chốt cửa cơ học trước khi gắn cố định).
- [ ] Cấp nguồn ESP32 đã nạp `wifi_secrets.h`; xác nhận trên `/dashboard/panel` nhận `availability` + gói `telemetry` mới, trạng thái chuyển `ESP32 THẬT ONLINE`.
- [ ] Thử công tắc từ Reed (`OPEN` ↔ `CLOSED`): xác nhận khi `OPEN`, nút `LOCK`/`UNLOCK` trên Web bị khóa và lệnh bị từ chối với `door_open` / `door_not_closed`.
- [ ] Khi Reed `CLOSED`, thử nút Web **UNLOCK** và **LOCK**: xác nhận nhận đúng `ESP32 ACK EXECUTED` khớp `request_id` trong `< 8 giây`, servo xoay `90°`/`0°`, LED/còi đúng chu kỳ.
- [ ] Thử quẹt thẻ RFID chưa đăng ký (xác nhận `DENY`, LED đỏ + còi 800 ms) và thẻ đã đăng ký trong `rfid_cards` (chỉ bật `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED=true` sau khi kiểm tra lookup).
- [ ] Rút nguồn hoặc ngắt mạng ESP32: xác nhận LWT báo `OFFLINE` (hoặc watchdog 35 giây chuyển `OFFLINE`), quẹt thẻ RFID lúc offline bị từ chối cục bộ (`rfid_denied_offline`).

### Giai đoạn 4 — Bật mở khóa tự động bằng khuôn mặt có giám sát (Admin Opt-In Only)
- [ ] Mặc định tính năng này **luôn TẮT** cho đến khi quản trị viên có thẩm quyền chủ động bật:
  - `SMARTLOCK_FACE_AUTO_UNLOCK=true`
  - `SMARTLOCK_FACE_REQUIRE_SCAN=true`
  - `SMARTLOCK_FACE_ALLOWED_IDS=user01` (đúng mã giả danh được cấp phép)
- [ ] Kiểm tra chặn an toàn: đứng trước camera **không bấm nút** → không mở khóa; người ngoài allowlist / `UNKNOWN` / `NO_FACE` → không mở khóa; cửa đang `OPEN` → bị chặn bởi Reed; ESP32 offline → bị chặn.
- [ ] Kiểm tra mở khóa hợp lệ có giám sát: Reed `CLOSED`, ESP32 `ONLINE`, bấm **Nhận diện gương mặt** với `user01` → đủ 3 khung liên tiếp → gửi `UNLOCK` (`source: "face"`) → trang Camera chỉ báo mở khóa thành công sau khi nhận đúng `ESP32 ACK EXECUTED` khớp `request_id` trong `8 giây`.

---

## 8. Chạy bộ kiểm thử độc lập

Chạy toàn bộ lệnh kiểm thử từ thư mục gốc `SmartLock_Group23_Local`:

```powershell
# 1. Bộ kiểm thử Python W12 (dùng venv cục bộ face-ai\.venv)
.\face-ai\.venv\Scripts\python.exe -B -m unittest discover -s .\face-ai\tests -p "test_face_ai*.py" -v

# 2. Bộ kiểm thử flow & hợp đồng Node-RED (không cần dịch vụ ngoài)
node .\tests\check_flow.js
node .\tests\check_dashboard.js
node .\tests\check_supabase.js
node .\tests\check_email.js
node .\tests\check_camera.js
node .\face-ai\tests\test_node_red.js

# 3. Kiểm thử biên giao thức C++ & build PlatformIO ESP32
.\face-ai\.venv\Scripts\python.exe .\tests\check_firmware.py

# 4. Kiểm thử tích hợp cô lập (yêu cầu phần mềm cục bộ trên Windows)
node .\tests\check_browser.js
node .\tests\check_mqtt_acl.js
```

### Yêu cầu tiên quyết tùy chọn trên Windows cho kiểm thử cô lập
- `tests/check_browser.js`: Yêu cầu đã cài đặt **Node-RED**, các module palette (`@flowfuse/node-red-dashboard`, `node-red-node-email`) và trình duyệt **Google Chrome** (hoặc Chromium) trên máy cục bộ.
- `tests/check_mqtt_acl.js`: Yêu cầu đã cài đặt **Eclipse Mosquitto** (`mosquitto` và `mosquitto_passwd` khả dụng trong `PATH` hoặc thư mục cài đặt chuẩn).
- `tests/check_firmware.py`: Yêu cầu trình biên dịch C++ (`g++`/MinGW) cho bài test biên `smartlock_protocol.h` và **PlatformIO** (`pio`) cho bản build `esp32`.
- Python tests: Chạy bằng `.\face-ai\.venv\Scripts\python.exe` (hoặc trình thông dịch Python cục bộ có đủ `opencv-contrib-python` và `paho-mqtt`).

---

## 9. Kiểm thử độc lập và bằng chứng xác minh

| Hạng mục kiểm thử | Tệp / Phạm vi | Kết quả | Ghi chú phạm vi thực tế |
| --- | --- | --- | --- |
| Build firmware ESP32 & test biên C++11 | `tests/check_firmware.py`, `firmware/` | **PASS** | Biên dịch PlatformIO `[env:esp32]` thành công; test biên giao thức `smartlock_protocol.h` đạt. |
| Kiểm tra cấu trúc flow hợp nhất | `tests/check_flow.js` | **PASS** | Xác nhận 1 flow duy nhất `node-red/SmartLock_Group23.json`, không Wokwi/public broker, không lộ secret. |
| Bộ giảm trạng thái & chốt lệnh Dashboard | `tests/check_dashboard.js` | **PASS** | Watchdog 35 s, ACK 8 s, khóa liên động Reed, phân quyền `web`/`rfid`/`face`, replay/cooldown. |
| Tích hợp Supabase (cô lập) | `tests/check_supabase.js` | **PASS** | Kiểm tra PostgREST, fail-closed RFID lookup, kiểm tra private Storage JPEG `< 1,5 MB`, ẩn secret (fixture phần mềm, không ghi dữ liệu mới lên cloud). |
| Cảnh báo Email W14 (cô lập) | `tests/check_email.js` | **PASS** | Whitelist sự kiện, cooldown, giới hạn 10 email/giờ, watchdog 120 s (fixture phần mềm, không gửi email thật). |
| MJPEG Viewer & phục hồi stall | `tests/check_camera.js` | **PASS** | Kiểm thử độc lập phát hiện treo luồng MJPEG, tự nối lại và chuyển dự phòng `/capture`. |
| Trình duyệt Chrome + Node-RED cô lập | `tests/check_browser.js` | **PASS** | Khởi chạy Node-RED cô lập trên flow chính thức + Chrome headless, xác minh vòng lặp ACK thực tế trên UI. |
| Mosquitto ACL thật cô lập | `tests/check_mqtt_acl.js` | **PASS** | Khởi chạy Mosquitto cục bộ với `allow_anonymous false` + `config/mqtt.acl.example`, xác nhận phân quyền từng vai trò. |
| Python W12 & hợp đồng Node-RED W12 | `face-ai/tests/test_face_ai*.py`, `face-ai/tests/test_node_red.js` | **PASS** | Enrollment/consent, LBPH train/recognize/delete, `--trusted-mqtt`, `--on-demand` 12 s, schema sự kiện. |
| Phần cứng camera ESP32-CAM OV3660 | Trên mạng LAN riêng | **PASS (Camera)** | `/capture` trả 3 ảnh JPEG hợp lệ khi `/stream` MJPEG phát 40 khung. Thử đồng thời riêng: MJPEG đọc 36 chunk, W12/OpenCV xử lý 3 khung với mô hình OV3660 đã huấn luyện, kèm 1 ảnh chụp sự kiện thật `2710 byte` JPEG (cả 3 khung W12 đều `NO_FACE`, không lưu ảnh, không phát lệnh MQTT). Trước đó người dùng đã xác minh nhận diện `user01` thành công trên giao diện web với 15 mẫu OV3660. |
| Phần cứng ESP32 khóa chính (Servo, RFID, Reed, SW-420) | Mạch `esp32_door_01` thật | **CHƯA KIỂM THỬ** | Không gắn mạch ESP32 khóa chính trong đợt tích hợp này; chưa khẳng định tác động cơ khí servo hay mở khóa tự động trên cửa thật cho đến khi hoàn tất Giai đoạn 3–4 có giám sát. |

---

## 10. Tài liệu thiết kế và cấu hình liên quan

- Đặc tả giao thức MQTT v1 & mã lỗi ACK: [config/MQTT.md](config/MQTT.md)
- Cấu hình mẫu Mosquitto (localhost mặc định + LAN tùy chọn): [config/mosquitto.conf.example](config/mosquitto.conf.example)
- Bảng phân quyền MQTT theo vai trò (least-privilege ACL): [config/mqtt.acl.example](config/mqtt.acl.example)
- Mẫu biến môi trường runtime (tất cả mặc định tắt): [config/smartlock.env.example](config/smartlock.env.example)
- Mẫu tệp bí mật Wi-Fi & broker LAN cho ESP32: [firmware/include/wifi_secrets.example.h](firmware/include/wifi_secrets.example.h)
- Header chính sách giao thức C++11: [firmware/include/smartlock_protocol.h](firmware/include/smartlock_protocol.h)
- Lược đồ cơ sở dữ liệu & bucket riêng tư Supabase: [supabase/schema.sql](supabase/schema.sql)
- Flow Node-RED hợp nhất chính thức: [node-red/SmartLock_Group23.json](node-red/SmartLock_Group23.json)
- Hướng dẫn chi tiết W12 Face AI (đăng ký, huấn luyện, `--on-demand`, kiểm thử): [face-ai/README.md](face-ai/README.md)
