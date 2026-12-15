# Nhóm 23 — Supabase cho Smart Lock (Node-RED Dashboard 2.0)

**Trạng thái:** Tích hợp luồng Supabase (Database + private Storage + RFID v1 authorizer) vào điểm quyết định lệnh chung của Node-RED theo giao thức MQTT v1 ([config/MQTT.md](../config/MQTT.md)). Hệ thống **chưa gửi HTTP thật** trong kiểm thử offline và luôn giữ các cờ kích hoạt ở trạng thái **tắt mặc định (`false`)** khi import. Dự kiến dùng Supabase Free theo hạn mức hiện hành; không mặc định tài nguyên miễn phí không giới hạn.

## 1. Kiến trúc một JSON chính thức & tệp liên quan

- **Một tệp flow Node-RED chính thức duy nhất (sanitized saved flow):** là nguồn chuẩn duy nhất gom đầy đủ Dashboard, Camera/Face AI, Email cảnh báo (W14) và Supabase trong cùng một workspace — **không import chồng chéo các bản flow lẻ/cũ** để tránh trùng broker, trùng subscription MQTT và trùng tác dụng phụ.
- `supabase/schema.sql`: chạy một lần trong Supabase SQL Editor để tạo `rfid_cards`, `access_logs`, index, RLS (thu hồi quyền `anon`/`authenticated`) và bucket Storage **private** `smartlock-events` (chỉ JPEG ≤ 1,5 MB). Không reset/migrate lại schema đang dùng.
- `supabase/functions/*.js`: mã nguồn các function Node-RED của tab Supabase (đồng bộ với flow đã lưu).
- `config/MQTT.md`: đặc tả chuẩn MQTT v1 (`availability`, `telemetry`, `events`, `command`, `ack`) cho `esp32_door_01`.

**Nguyên tắc tách lớp:** Firmware ESP32 **không** gọi Supabase trực tiếp; chỉ tiến trình Node-RED trên máy chủ LAN gọi Supabase REST/Storage API bằng `SMARTLOCK_SUPABASE_SECRET_KEY`. Không đặt secret key, email cá nhân, hoặc ảnh khuôn mặt thô trong UI, JSON flow, SQL hay Git.

## 2. Chuẩn bị Supabase & biến môi trường tiến trình

1. Mở project Supabase hiện có **smartlock-group23** tại [Supabase Dashboard](https://supabase.com/dashboard) và xác nhận Project URL là `https://tssegmotkxjalawwdiem.supabase.co`.
2. Kiểm tra các bảng `rfid_cards`, `access_logs` và bucket private `smartlock-events`. Chỉ chạy `supabase/schema.sql` trong SQL Editor của project này nếu cần tạo thành phần còn thiếu.
3. Trong **Project Settings → API Keys**, lấy **Project URL** (`https://PROJECT_REF.supabase.co`) và tạo/lấy secret key dạng **`sb_secret_...`** (không dùng publishable/anon key).
4. Khai báo `SMARTLOCK_SUPABASE_SECRET_KEY` **chỉ trong môi trường tiến trình chạy Node-RED** (không lưu trong flow JSON hay tab Environment Variables của flow):

```powershell
$env:SMARTLOCK_SUPABASE_SECRET_KEY = "sb_secret_GIA_TRI_THAT_CUA_BAN"
node-red
```

Hoặc với **CMD** trong cùng cửa sổ khởi động Node-RED:

```bat
set SMARTLOCK_SUPABASE_SECRET_KEY=sb_secret_GIA_TRI_THAT_CUA_BAN
node-red
```

Nếu chạy Node-RED qua Windows Service / PM2 / Docker, phải cấu hình biến môi trường trên chính tiến trình đó và bảo vệ Node-RED editor bằng mật khẩu.

## 3. Các cờ cấu hình an toàn (tắt mặc định)

Đặt cấu hình Supabase trong môi trường tiến trình Node-RED trước khi khởi chạy. Các cờ tính năng mặc định tắt.

| Biến | Mặc định | Ý nghĩa & ràng buộc |
|---|---|---|
| `SMARTLOCK_SUPABASE_ENABLED` | `false` | Bật/tắt toàn bộ ghi `access_logs` và đọc `/history` |
| `SMARTLOCK_SUPABASE_URL` | *(trống)* | Project URL hợp lệ dạng `https://PROJECT_REF.supabase.co` |
| `SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED` | `false` | Cho phép tra cứu `rfid_cards` với `rfid_scan` v1 hợp lệ, không buffer |
| `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED` | `false` | Chỉ bật sau khi đã kiểm thử broker xác thực và cơ cấu khóa thật; khi `false`, thẻ hợp lệ chỉ ghi `rfid_authorized` và **không** phát ý định `UNLOCK` |
| `SMARTLOCK_SUPABASE_STORAGE_ENABLED` | `false` | Tùy chọn: chỉ chụp `/capture` cho sự kiện nghiêm trọng (`forced_entry`, `tamper_vibration`) không buffer |
| `SMARTLOCK_CAMERA_CAPTURE_URL` | *(trống)* | Bắt buộc IPv4 LAN riêng (RFC1918) đúng đường dẫn `/capture`, ví dụ `http://192.168.1.9/capture` |

`SMARTLOCK_SUPABASE_SECRET_KEY` không nằm trong bảng biến của flow JSON mà được `env.get()` đọc từ `process.env`. Khuyến nghị bật trước `SMARTLOCK_SUPABASE_ENABLED=true`, sau đó mới bật từng cờ `LOOKUP` → kiểm thử thực tế → cuối cùng mới cân nhắc `UNLOCK` hoặc `STORAGE`.

## 4. Luồng vận hành thực tế (Operational Flow)

### 4.1 Chuẩn hóa đầu vào (`normalize.js`)
- Nhận sự kiện **không retained** từ:
  - `smartlock/hoc_duong/esp32_door_01/events` (thiết bị thật `esp32_door_01`, whitelist sự kiện đã biết + hai sự kiện ACK audit nội bộ `command_executed`, `command_rejected` do bộ giảm tải telemetry/ACK chung gửi qua Link với `event_id` dạng `<session>-ack-<request>`).
  - `smartlock/group23/private/face_event` (chỉ chấp nhận ESP32-CAM `source="esp32_camera"`, `camera_id="ov3660"`, `door_action="NONE"`, `session_id` UUIDv4, `frame_seq > 0`, `timestamp` mới trong ngưỡng `±15s`, và kiểm tra nhất quán `face_count=1`, `threshold > 0`, `distance`, `person_id`).
- **Khóa chống trùng ổn định (`event_key`):** ưu tiên dùng `event_id` từ firmware (dạng `<32 hex session_id>-<counter>`, ví dụ `0123456789abcdef0123456789abcdef-000001`) để tạo `evt_esp32_door_01_<event_id>`. Nhờ đó bản ghi `access_logs` ban đầu và bản cập nhật `image_path` sau khi tải ảnh khớp cùng một hàng qua `on_conflict=event_key`.
- **Điều kiện tra cứu RFID v1:** chỉ khởi chạy `lookup` khi `SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED=true` và sự kiện `rfid_scan` thỏa đầy đủ: không retained, `v === 1`, `buffered === false`, `device_id === "esp32_door_01"`, `session_id` gồm 32 ký tự hex thường, `event_id` đúng dạng `<session_id>-<số đếm thập phân>` khớp chính xác `session_id`, `uptime_ms` là số nguyên an toàn `>= 0`, và UID hex viết hoa hợp lệ (8/14/20 ký tự). Metadata xác thực được truyền riêng qua `msg._sb.rfid = { eventId, sessionId, scanUptimeMs }` và **tuyệt đối không** thêm cột lạ vào payload ghi `access_logs`.
- **Chống lặp/phát lại (replay) & bộ nhớ đệm có giới hạn:**
  - RFID: lọc trùng theo `event_id` và cooldown `4s` theo UID với cache giới hạn tuổi và số lượng phần tử. Các bản tin `rfid_scan` bị `buffered: true`, thiếu `v: 1`, thiếu/sai `session_id`, sai `event_id` hoặc định dạng cũ có thể được ghi audit nhưng **không bao giờ** kích hoạt ủy quyền.
  - Face AI: lọc replay theo `(session_id, frame_seq)` tăng dần và lấy mẫu audit theo cửa sổ thời gian (`face_unknown`: 60s, `face_recognized`: 300s). Face AI ở tab Supabase **chỉ ghi audit, không bao giờ phát lệnh khóa/mở**.
  - Sự kiện `EVENT` và `ACK audit` (`command_executed`, `command_rejected`) vẫn được chấp nhận ghi log kể cả khi xác nhận trễ vài giây.

### 4.2 Ủy quyền RFID qua điểm quyết định chung (`prepare_lookup.js` → `lookup_result.js`)
- `prepare_lookup.js` gửi `GET /rest/v1/rfid_cards?uid=eq.<UID>&select=uid,enabled&limit=1` và giữ nguyên `msg._sb.record` cùng `msg._sb.rfid`.
- `lookup_result.js` chỉ chấp nhận khi HTTP `200`, JSON phản hồi là mảng đúng **1 phần tử** có `uid` khớp tuyệt đối và `enabled === true`, đồng thời `door_state === "closed"`. Nếu JSON lỗi định dạng, sai số dòng, HTTP lỗi, thẻ bị tắt hoặc cửa đang `open` → từ chối an toàn, không bao giờ mở khóa.
- Ba ngõ ra của `lookup_result.js`:
  1. **Ngõ 1 — Ý định lệnh chuẩn hóa (gửi vào cổng quyết định lệnh chung của Node-RED):**
     - Hợp lệ + cửa `closed` + `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED=true`: `{ smartlockOrigin: "rfid", rfid: { eventId, sessionId, scanUptimeMs }, payload: { action: "command", command: "UNLOCK" } }`.
     - Hợp lệ + cửa `closed` + unlock flag đang `false`: `null` (không mở và không báo từ chối).
     - Không hợp lệ / bị tắt / lỗi HTTP / payload lỗi / cửa `open`: phát ý định `DENY` có bảo vệ với cùng `smartlockOrigin: "rfid"` và `rfid` metadata (`payload: { action: "command", command: "DENY" }`) để firmware chỉ báo LED đỏ + còi (không xoay servo).
     - **Không có function nào trong `supabase/functions/` được phép chứa topic MQTT `/command` hay publish trực tiếp ra broker.** Cổng lệnh chung của Node-RED chịu trách nhiệm kiểm tra session đang hoạt động, đặt `request_id`/`expires_uptime_ms`, publish lệnh v1 và khớp ACK.
  2. **Ngõ 2 — Bản tin audit nội bộ (nối nhánh cục bộ qua Link, không publish MQTT):**
     - Mang `topic: "smartlock/hoc_duong/esp32_door_01/events"`, `retain: false`, `payload: { device_id, event, source: "supabase_authorizer", detail, uid, door_state, lock_state, event_uptime_sec, buffered: false }` (với `event` là `rfid_authorized` hoặc `access_denied`) và `_sb.record` đúng lược đồ `access_logs`.
     - Đi **trực tiếp qua Link nội bộ** tới `prepare_insert.js` (ghi vào `access_logs`) và cổng cảnh báo Email W14 (`function_email_gate.js`, chỉ gửi cảnh báo cho `access_denied`, bỏ qua `rfid_authorized`). Không giả mạo ESP32 trên MQTT `/events`.
  3. **Ngõ 3 — Báo cáo an toàn cho vận hành:** không chứa secret, không chứa header hay raw response từ Supabase.

### 4.3 Lưu ảnh sự kiện nghiêm trọng (`capture_prepare.js` → `capture_result.js` → `storage_result.js`)
- Mặc định tắt (`SMARTLOCK_SUPABASE_STORAGE_ENABLED=false`). Chỉ chạy khi nhận `forced_entry` hoặc `tamper_vibration` thực tế từ `esp32_door_01`, không retained và `buffered === false`.
- Quy trình: `GET http://<IP_LAN>/capture` → kiểm tra chữ ký JPEG (`0xFF 0xD8 ... 0xFF 0xD9`) và dung lượng `<= 1,5 MB` → `POST /storage/v1/object/smartlock-events/events/esp32_door_01/YYYY-MM-DD/<event_key>.jpg` → upsert `image_path` vào đúng hàng `access_logs` theo `on_conflict=event_key`.
- Trang `/history` chỉ hiển thị 50 dòng gần nhất với 4 ký tự cuối của UID và nhãn `"Có ảnh riêng tư"`, không hiển thị ảnh trực tiếp trên web.

## 5. Quản lý thẻ RFID (không còn bước mô phỏng RFID cũ)

Thêm hoặc cập nhật thẻ trong Supabase SQL Editor bằng UID đọc từ Serial thật của ESP32 (chữ hex viết hoa, 8/14/20 ký tự):

```sql
insert into public.rfid_cards (uid, label, enabled)
values ('A1B2C3D4', 'The demo 01', true)
on conflict (uid) do update
set label = excluded.label, enabled = excluded.enabled;
```

Thu hồi thẻ:

```sql
update public.rfid_cards set enabled = false where uid = 'A1B2C3D4';
```

- **Đã loại bỏ toàn bộ hướng dẫn mô phỏng RFID/inject kiểu cũ** (không tạo payload legacy không có `v: 1` / `session_id` / `event_id` để thử mở khóa).
- Kiểm thử logic offline được thực hiện bằng bộ unit test Node.js độc lập (không gửi HTTP, không nối broker thật).
- Khi kiểm thử phần cứng thật với ESP32 v1 trên broker LAN có xác thực:
  1. Bật `SMARTLOCK_SUPABASE_ENABLED=true` và `SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED=true`, giữ `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED=false`.
  2. Quẹt thẻ thật trên đầu đọc RFID của `esp32_door_01` khi cửa `closed` để xác nhận `access_logs` ghi `rfid_scan` + `rfid_authorized` (không mở cửa), và quẹt thẻ chưa đăng ký/cửa mở để xác nhận `access_denied` + `DENY` + ACK audit (`command_executed`/`command_rejected`).
  3. Chỉ bật `SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED=true` khi đã xác nhận broker xác thực, Reed switch hoạt động chính xác và cơ cấu servo an toàn.

## 6. Chế độ trả về của các HTTP Request node & Email trong flow chính thức

Các chế độ `ret` đã được kiểm chứng trên flow Node-RED đã lưu và phải giữ nguyên:

| Node / Chức năng | Phương thức & đích | Chế độ trả về (`ret`) | Ghi chú |
|---|---|---|---|
| `sl23_sb_log_post` (`prepare_insert`) | `POST /rest/v1/access_logs?on_conflict=event_key` | **`txt`** (UTF-8 string) | `Prefer: resolution=ignore-duplicates,return=minimal` |
| `sl23_sb_image_log_post` (`storage_result`) | `POST /rest/v1/access_logs?on_conflict=event_key` | **`txt`** (UTF-8 string) | `Prefer: resolution=merge-duplicates,return=minimal` |
| Tra cứu RFID (`prepare_lookup`) | `GET /rest/v1/rfid_cards?...` | **`obj`** (parsed JSON) | `lookup_result.js` cũng tự bảo vệ nếu payload sai kiểu |
| Đọc lịch sử (`history_request`) | `GET /rest/v1/access_logs?...` | **`obj`** (parsed JSON) | 50 bản ghi mới nhất, che UID |
| Chụp ảnh camera (`capture_prepare`) | `GET http://<IP_LAN>/capture` | **`bin`** (binary Buffer) | Kiểm tra JPEG header/footer và `<= 1,5 MB` |
| Email cảnh báo (W14 Gmail SMTP) | Basic TLS SMTP | *(SMTP out)* | Để trống ô `To` trên node, nhận người nhận duy nhất qua `msg.to` từ `SMARTLOCK_EMAIL_TO` |

## 7. Đảm bảo không trùng tác dụng phụ & ranh giới độ tin cậy

- **Không lặp bản tin MQTT / không ghi trùng DB:** tab Supabase không có node MQTT Out; mọi kết quả `rfid_authorized`/`access_denied` đi thẳng qua Link nội bộ tới `prepare_insert` và Email gate W14 nên không quay vòng qua `normalize.js`. Mọi lệnh khóa/mở đi qua duy nhất cổng quyết định lệnh chung.
- **Ghi DB lũy đẳng (idempotent):** `access_logs` dùng `on_conflict=event_key` (`evt_esp32_door_01_<event_id>` cho sự kiện thiết bị/ACK và `auth_esp32_door_01_<event_id>_<event>` cho kết quả ủy quyền RFID), kết hợp `merge-duplicates` khi gắn `image_path` để không tạo hàng trùng.
- **Chống spam/replay có giới hạn bộ nhớ:** cache `event_id` RFID, cooldown UID `4s`, kiểm tra `frame_seq` Face AI và giới hạn email 10 thư/giờ + cooldown theo loại sự kiện đều giữ nguyên.
- **Ranh giới độ tin cậy:** `rfid_authorized` chỉ xác nhận UID hợp lệ trên Supabase và cửa `closed` tại thời điểm quét; không chứng minh chốt cơ khí đã mở. Kết quả thực thi lệnh chỉ được ghi nhận qua ACK đã khớp (`command_executed`/`command_rejected`), và `lock_state` trên ESP32 phản ánh trạng thái servo đã ra lệnh (không có cảm biến chốt vật lý).

## 8. Tài liệu tham khảo chính thức

- Giao thức MQTT v1 nội bộ: [config/MQTT.md](../config/MQTT.md)
- Supabase REST API: https://supabase.com/docs/guides/api
- Supabase API Keys (secret keys): https://supabase.com/docs/guides/getting-started/api-keys
- Supabase RLS: https://supabase.com/docs/guides/database/postgres/row-level-security
- Supabase Storage standard uploads: https://supabase.com/docs/guides/storage/uploads/standard-uploads
- Supabase private bucket access control: https://supabase.com/docs/guides/storage/security/access-control
- Node-RED environment variables: https://nodered.org/docs/user-guide/environment-variables
