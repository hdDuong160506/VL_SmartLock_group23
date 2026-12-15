# Smart Lock MQTT Protocol v1 (`esp32_door_01`)

This document defines the canonical MQTT v1 protocol, topic layout, payload schemas, validation rules, reason codes, and safety guarantees implemented by the ESP32 hardware firmware ([main.cpp](../firmware/src/main.cpp)) and pure C++11 policy header ([smartlock_protocol.h](../firmware/include/smartlock_protocol.h)).

---

## 1. Broker, Network & Security Policy

- **No public or default broker**: Default builds compile without `firmware/include/wifi_secrets.h` and remain offline if local credentials are absent.
- **Local secrets file**: Copy `firmware/include/wifi_secrets.example.h` to `firmware/include/wifi_secrets.h` (gitignored via `firmware/.gitignore`). Required defines:
  - `WIFI_SSID` (non-empty)
  - `WIFI_PASSWORD`
  - `SMARTLOCK_MQTT_HOST` (strictly private RFC1918 IPv4: `10.0.0.0/8`, `172.16.0.0/12`, or `192.168.0.0/16`)
  - `SMARTLOCK_MQTT_PORT` (`1..65535`, default `1883`)
  - `SMARTLOCK_MQTT_USER` (non-empty)
  - `SMARTLOCK_MQTT_PASSWORD` (non-empty)
- **Authentication & session hygiene**:
  - Uses authenticated `PubSubClient::connect` with `cleanSession = true` and `PubSubClient` buffer size `1024` bytes.
  - Generates a fresh, cryptographically random 32 lowercase hex `session_id` via ESP32 hardware RNG (`esp_random`) **before** registering the MQTT Last Will and Testament (LWT) on every connect/reconnect attempt.
  - Resubscribes to `command` on every connection before publishing retained `availability` with `"online": true`.
  - Secrets are never logged over Serial or published over MQTT.
  - Non-blocking Wi-Fi and MQTT reconnect intervals ensure local tamper/Reed/RFID handling continues without hanging `loop()`.
- **No offline RFID bypass**: No UIDs are embedded in firmware. When MQTT is disconnected, RFID scans are denied locally (red LED + buzzer) and audited via `rfid_denied_offline`.

---

## 2. Topic Layout

Single device topic base:

```text
smartlock/hoc_duong/esp32_door_01
```

| Topic | Direction | Retained | QoS / Notes |
| --- | --- | --- | --- |
| `smartlock/hoc_duong/esp32_door_01/availability` | Device -> Broker | **Yes** | Offline LWT (QoS 1, retained) registered before connect; explicit online published after `command` subscription |
| `smartlock/hoc_duong/esp32_door_01/telemetry` | Device -> Broker | **No** | First fresh message on reconnect, heartbeat every `<= 10 s`, immediate on door change and command execution |
| `smartlock/hoc_duong/esp32_door_01/events` | Device -> Broker | **No** | Bounded RAM queue (`10` slots) retries offline events with original `session_id`, `event_id`, `uptime_ms`, and `"buffered": true` |
| `smartlock/hoc_duong/esp32_door_01/command` | Server -> Device | **No** | Canonical v1 commands only; resubscribed on every connect |
| `smartlock/hoc_duong/esp32_door_01/ack` | Device -> Broker | **No** | Correlated execution/rejection result for commands with a valid parsed `request_id` |

---

## 3. Payload Schemas

All `uptime_ms` values use ESP32 monotonic 64-bit time (`esp_timer_get_time() / 1000`).
`lock_state` and `actuator_target` reflect the **commanded servo state only** (there is no physical bolt position sensor); `door_state` reflects the physical Reed switch (`INPUT_PULLUP`, `LOW` = `"closed"`, `HIGH` = `"open"`).

### 3.1 Availability (`availability`, retained)

```json
{
  "v": 1,
  "device_id": "esp32_door_01",
  "session_id": "0123456789abcdef0123456789abcdef",
  "online": true
}
```

- `v`: integer `1`.
- `device_id`: `"esp32_door_01"`.
- `session_id`: 32 lowercase hex characters identifying the active MQTT session.
- `online`: `true` after successful connect + subscribe; `false` via LWT on unexpected disconnect.

### 3.2 Telemetry (`telemetry`, non-retained)

```json
{
  "v": 1,
  "device_id": "esp32_door_01",
  "session_id": "0123456789abcdef0123456789abcdef",
  "uptime_ms": 42150,
  "uptime_sec": 42,
  "door_state": "closed",
  "lock_state": "locked",
  "actuator_target": "locked",
  "source": "heartbeat"
}
```

- `door_state`: `"closed"` | `"open"` (physical Reed switch).
- `lock_state`: `"locked"` | `"unlocked"` (last commanded servo state).
- `actuator_target`: `"locked"` | `"unlocked"` (commanded servo target).
- `source`: `"reconnect"` | `"heartbeat"` | `"reed_sensor"` | `"web"` | `"rfid"` | `"face"`.
- **Guarantees**: Published non-retained; retained telemetry must never authorize commands; telemetry is never treated as command ACK.

### 3.3 Device Events (`events`, non-retained)

```json
{
  "v": 1,
  "device_id": "esp32_door_01",
  "session_id": "0123456789abcdef0123456789abcdef",
  "event_id": "0123456789abcdef0123456789abcdef-000001",
  "uptime_ms": 42150,
  "door_state": "closed",
  "lock_state": "locked",
  "event": "rfid_scan",
  "detail": "Gui UID len may chu xac thuc",
  "source": "rfid_reader",
  "event_uptime_sec": 42,
  "buffered": false,
  "uid": "A1B2C3D4"
}
```

- `event_id`: unique `<session_id>-<monotonic_counter>` preserved unchanged if buffered in RAM.
- `buffered`: `false` when delivered live; `true` when replayed from the offline RAM queue after reconnect.
- `uid`: uppercase hexadecimal UID string (included only for RFID events).
- **Server-side RFID rule**: Authorization nodes must only act on `rfid_scan` events that have `buffered == false` and a `session_id` matching the device's current online session. Buffered offline events must never trigger commands.

#### Event Names

| `event` | `source` | `uid` | Description |
| --- | --- | --- | --- |
| `rfid_scan` | `rfid_reader` | Yes (uppercase hex) | Card scanned while MQTT connected; requests server-side authorization |
| `rfid_denied_offline` | `rfid_reader` | Yes (uppercase hex) | Card scanned while MQTT disconnected; denied locally (red LED + 800 ms beep) |
| `door_changed` | `reed_sensor` | No | Debounced physical Reed transition (`closed` <-> `open`) |
| `forced_entry` | `reed_sensor` | No | Door opened while `lock_state == "locked"` (red LED + 2000 ms beep) |
| `tamper_vibration` | `sw420_sensor` | No | SW-420 vibration detected outside 1500 ms servo blanking window (3000 ms cooldown, red LED + 1000 ms beep) |
| `lock_rejected_door_open` | command `source` | No | `LOCK` command rejected because physical Reed switch reported `open` |
| `unlock_rejected_door_open` | command `source` | No | `UNLOCK` command rejected because physical Reed switch reported `open` |

### 3.4 Canonical Command (`command`, non-retained)

```json
{
  "v": 1,
  "command": "UNLOCK",
  "request_id": "0123456789abcdef0123456789abcdef",
  "source": "web",
  "session_id": "0123456789abcdef0123456789abcdef",
  "issued_uptime_ms": 42000,
  "expires_uptime_ms": 47000
}
```

| Field | Type / Format | Validation Rules |
| --- | --- | --- |
| `v` | integer | Must equal `1`; legacy `action`-only payloads are rejected |
| `command` | string | `"LOCK"`, `"UNLOCK"`, or `"DENY"` (exact uppercase) |
| `request_id` | string | `24..32` lowercase hex (`[0-9a-f]{24,32}`) |
| `source` | string | `"web"`, `"rfid"`, or `"face"` |
| `session_id` | string | `32` lowercase hex matching the device's current active session |
| `issued_uptime_ms` | `uint64` | Future skew must be `<= 1000 ms` (`issued <= now + 1000`) |
| `expires_uptime_ms` | `uint64` | TTL `expires - issued` must be in `1..8000 ms`, and `now < expires` |

#### Source Authorization Matrix

| `command` | Allowed `source` values | Servo Action | Reed Closed Required | Cooldown / Cadence |
| --- | --- | --- | --- | --- |
| `LOCK` | `"web"` only (`"rfid"` and `"face"` rejected) | Move to `0°`, beep 120 ms | Yes (`closed` required) | `>= 750 ms` servo cooldown |
| `UNLOCK` | `"web"`, `"rfid"`, `"face"` | Move to `90°`, green LED 2.5 s, beep 120 ms | Yes (`closed` required) | `>= 750 ms` servo cooldown |
| `DENY` | `"rfid"` only (`"web"` and `"face"` rejected) | None (red LED 2.5 s + beep 800 ms) | No | `>= 750 ms` bounded notice cadence |

### 3.5 Command ACK (`ack`, non-retained)

```json
{
  "v": 1,
  "device_id": "esp32_door_01",
  "session_id": "0123456789abcdef0123456789abcdef",
  "request_id": "0123456789abcdef0123456789abcdef",
  "command": "UNLOCK",
  "source": "web",
  "status": "EXECUTED",
  "reason": "ok",
  "uptime_ms": 42180,
  "door_state": "closed",
  "lock_state": "unlocked",
  "actuator_target": "unlocked"
}
```

- Published **only** when the incoming JSON object contains a safely parsed valid `request_id` (`24..32` lowercase hex). Malformed JSON, wrong topic, oversized frames (`>= 512` bytes), or missing/invalid `request_id` frames are silently dropped without emitting an ACK.
- Executed `LOCK`/`UNLOCK` commands emit an immediate non-retained telemetry snapshot after publishing the ACK; controllers must correlate completion strictly from `ack`, never from `telemetry`.

---

## 4. ACK Status and Reason Codes

| `status` | `reason` | Meaning |
| --- | --- | --- |
| `EXECUTED` | `ok` | Command validated and executed (`LOCK`/`UNLOCK` moved servo; `DENY` triggered red LED + buzzer) |
| `REJECTED` | `invalid_version` | `v` missing, wrong type, or not equal to `1` |
| `REJECTED` | `invalid_payload` | Legacy `action` field present, or missing/wrong-type required v1 field |
| `REJECTED` | `invalid_command` | `command` is not `"LOCK"`, `"UNLOCK"`, or `"DENY"` |
| `REJECTED` | `unknown_source` | `source` is not `"web"`, `"rfid"`, or `"face"` |
| `REJECTED` | `unauthorized_source` | `source` not permitted for `command` (e.g., `rfid`/`face` requesting `LOCK`, or `web`/`face` requesting `DENY`) |
| `REJECTED` | `session_mismatch` | `session_id` invalid or does not match current active session (also rejects stale retained commands from prior sessions) |
| `REJECTED` | `future_issued` | `issued_uptime_ms` is more than `1000 ms` ahead of device `uptime_ms` |
| `REJECTED` | `invalid_deadline` | Missing/inverted deadline (`expires <= issued`) or TTL outside `1..8000 ms` |
| `REJECTED` | `expired` | Command deadline reached or passed (`now >= expires_uptime_ms`) |
| `REJECTED` | `door_open` | Physical Reed switch reports door is `open`; `LOCK` and `UNLOCK` are independently blocked |
| `REJECTED` | `cooldown` | Servo command within `750 ms` of prior accepted servo command, or `DENY` notice within `750 ms` bounded cadence |
| `REJECTED` | `duplicate` | `request_id` was already executed in the current session; servo is never actuated twice |
| `REJECTED` | `replay_cache_full` | Fail-closed rejection if replay protection cache has no evictable expired slot |

---

## 5. Safety & Replay Protection Guarantees

1. **Bounded frame parsing**: Incoming `command` frames are copied into a fixed `512`-byte stack buffer and rejected if empty or `>= 512` bytes, preventing unbounded heap allocations.
2. **Non-evictable live replay cache**:
   - Maximum live lifetime of any accepted command is `MAX_FUTURE_SKEW_MS (1000 ms) + MAX_COMMAND_TTL_MS (8000 ms) = 9000 ms`.
   - Minimum interval between accepted servo commands is `SERVO_COOLDOWN_MS (750 ms)`, bounding simultaneous live accepted servo requests to at most `12`.
   - The dedicated servo replay cache holds `24` entries (`16` entries for `DENY`), only records accepted requests, and refuses to evict any entry that is still unexpired (`now < expires_uptime_ms`) or within its cooldown window. Rejected/invalid traffic cannot evict live accepted servo requests.
3. **Fresh session isolation**: Rotating to a fresh 32 lowercase hex `session_id` on every MQTT reconnect ensures retained or delayed commands from previous sessions fail `session_mismatch`.
4. **Physical door interlock & tamper preservation**:
   - Reed switch (`GPIO27`, `INPUT_PULLUP`, `LOW` = closed) is debounced (`50 ms`) and checked independently for both `LOCK` and `UNLOCK`.
   - SW-420 (`GPIO26`) ignores servo movement for `1500 ms` and enforces a `3000 ms` alert cooldown.
   - All elapsed-time comparisons use wrap-safe subtraction on 64-bit monotonic `esp_timer_get_time() / 1000`.
