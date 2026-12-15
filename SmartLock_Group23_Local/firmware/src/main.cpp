#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <MFRC522.h>
#include <PubSubClient.h>
#include <SPI.h>
#include <WiFi.h>
#include <esp_system.h>
#if defined(__has_include)
#if __has_include(<esp_random.h>)
#include <esp_random.h>
#endif
#endif
#include <esp_timer.h>
#include <inttypes.h>

#include "smartlock_protocol.h"

// ================= 1. NETWORK & MQTT CONFIGURATION =================
// Copy firmware/include/wifi_secrets.example.h to firmware/include/wifi_secrets.h
// for local credentials. Default builds succeed without secrets and never connect
// to any public or default broker.
#if defined(__has_include)
#if __has_include("wifi_secrets.h")
#include "wifi_secrets.h"
#endif
#endif

#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif

#ifndef WIFI_PASSWORD
#define WIFI_PASSWORD ""
#endif

#ifndef SMARTLOCK_MQTT_HOST
#define SMARTLOCK_MQTT_HOST ""
#endif

#ifndef SMARTLOCK_MQTT_PORT
#define SMARTLOCK_MQTT_PORT 1883
#endif

#ifndef SMARTLOCK_MQTT_USER
#define SMARTLOCK_MQTT_USER ""
#endif

#ifndef SMARTLOCK_MQTT_PASSWORD
#define SMARTLOCK_MQTT_PASSWORD ""
#endif

const char* DEVICE_ID = "esp32_door_01";

const char* TOPIC_TELEMETRY    = "smartlock/hoc_duong/esp32_door_01/telemetry";
const char* TOPIC_EVENTS       = "smartlock/hoc_duong/esp32_door_01/events";
const char* TOPIC_COMMAND      = "smartlock/hoc_duong/esp32_door_01/command";
const char* TOPIC_ACK          = "smartlock/hoc_duong/esp32_door_01/ack";
const char* TOPIC_AVAILABILITY = "smartlock/hoc_duong/esp32_door_01/availability";

// ================= 2. REAL HARDWARE PINS (origin/Merge 8613cbf) =================
const int SERVO_PIN     = 13;
const int BUZZER_PIN    = 25;
const int SW420_PIN     = 26;
const int REED_PIN      = 27;  // INPUT_PULLUP: LOW = closed, HIGH = open
const int GREEN_LED_PIN = 32;  // Green LED: 2.5s pulse on successful unlock
const int RED_LED_PIN   = 33;  // Red LED: 2.5s pulse on tamper / denial
const int RFID_SS       = 5;
const int RFID_RST      = 22;

const int SERVO_LOCK_ANGLE   = 0;
const int SERVO_UNLOCK_ANGLE = 90;

const uint64_t LED_PULSE_MS            = 2500ULL;
const uint64_t REED_DEBOUNCE_MS        = 50ULL;
const uint64_t SW420_SERVO_IGNORE_MS   = 1500ULL;
const uint64_t SW420_ALERT_COOLDOWN_MS = 3000ULL;
const uint64_t TELEMETRY_INTERVAL_MS   = 10000ULL;
const uint64_t WIFI_RETRY_INTERVAL_MS  = 5000ULL;
const uint64_t MQTT_RETRY_INTERVAL_MS  = 3000ULL;

const uint16_t MQTT_BUFFER_SIZE        = 1024;
const size_t MAX_COMMAND_FRAME_BYTES   = 512;
const size_t MAX_PAYLOAD_JSON_BYTES    = 512;
const int MAX_EVENT_QUEUE              = 10;

// Capacity 24 exceeds max live accepted servo commands in 9s window / 750ms cooldown (12).
const size_t SERVO_REPLAY_CACHE_SIZE = 24;
const size_t DENY_REPLAY_CACHE_SIZE  = 16;

// ================= 3. RUNTIME STATE & OBJECTS =================
WiFiClient espClient;
PubSubClient mqtt(espClient);
Servo lockServo;
MFRC522 rfid(RFID_SS, RFID_RST);

bool isLocked = true;

bool reedRawClosed        = false;
bool reedStableClosed     = false;
uint64_t reedLastChangeMs = 0;

bool wasWifiConnected       = false;
bool mqttConfigWarned       = false;
uint64_t lastServoMoveMs    = 0;
bool hasAcceptedServoCmd    = false;
uint64_t lastAcceptedServoCmdMs = 0;
bool hasDenyNotice          = false;
uint64_t lastDenyNoticeMs   = 0;
bool hasVibAlert            = false;
uint64_t lastVibAlertMs     = 0;
uint64_t lastTelemetryMs    = 0;
bool hasWifiRetryAttempt    = false;
uint64_t lastWifiRetryMs    = 0;
bool hasMqttRetryAttempt    = false;
uint64_t lastMqttRetryMs    = 0;

// Non-blocking wrap-aware output timers
bool buzzerActive         = false;
uint64_t buzzerStartMs    = 0;
uint64_t buzzerDurationMs = 0;

bool greenLedActive         = false;
uint64_t greenLedStartMs    = 0;
uint64_t greenLedDurationMs = 0;

bool redLedActive         = false;
uint64_t redLedStartMs    = 0;
uint64_t redLedDurationMs = 0;

// Session & replay protection
char currentSessionId[smartlock::SESSION_ID_LEN + 1] = "";
uint64_t eventCounter = 0;
smartlock::ReplayCache<SERVO_REPLAY_CACHE_SIZE> servoReplayCache;
smartlock::ReplayCache<DENY_REPLAY_CACHE_SIZE> denyReplayCache;

// Bounded offline RAM event queue (fixed storage, preserves original event JSON)
char eventQueue[MAX_EVENT_QUEUE][MAX_PAYLOAD_JSON_BYTES];
int queueHead  = 0;
int queueTail  = 0;
int queueCount = 0;

// ================= 4. TIME, SESSION & CONFIG HELPERS =================
uint64_t monotonicMillis() {
  return static_cast<uint64_t>(esp_timer_get_time() / 1000LL);
}

void generateFreshSessionId() {
  char candidate[smartlock::SESSION_ID_LEN + 1];
  do {
    uint32_t words[4];
    for (int i = 0; i < 4; ++i) {
      words[i] = esp_random();
    }
    snprintf(candidate,
             sizeof(candidate),
             "%08" PRIx32 "%08" PRIx32 "%08" PRIx32 "%08" PRIx32,
             words[0],
             words[1],
             words[2],
             words[3]);
  } while (strcmp(candidate, currentSessionId) == 0);
  memcpy(currentSessionId, candidate, sizeof(currentSessionId));
}

bool hasWifiCredentials() {
  return strlen(WIFI_SSID) > 0;
}

bool hasValidMqttConfig() {
  return smartlock::isPrivateRfc1918Ipv4(SMARTLOCK_MQTT_HOST) &&
         SMARTLOCK_MQTT_PORT > 0 && SMARTLOCK_MQTT_PORT <= 65535 &&
         strlen(SMARTLOCK_MQTT_USER) > 0 &&
         strlen(SMARTLOCK_MQTT_PASSWORD) > 0;
}

bool isDoorClosedRaw() {
  return digitalRead(REED_PIN) == LOW;
}

const char* doorStateStr(bool closed) {
  return closed ? "closed" : "open";
}

const char* lockStateStr(bool locked) {
  return locked ? "locked" : "unlocked";
}

// ================= 5. HARDWARE OUTPUTS (NON-BLOCKING) =================
void beep(uint64_t durationMs) {
  digitalWrite(BUZZER_PIN, HIGH);
  buzzerActive = true;
  buzzerStartMs = monotonicMillis();
  buzzerDurationMs = durationMs;
}

void triggerGreenLed(uint64_t durationMs = LED_PULSE_MS) {
  digitalWrite(GREEN_LED_PIN, HIGH);
  greenLedActive = true;
  greenLedStartMs = monotonicMillis();
  greenLedDurationMs = durationMs;

  digitalWrite(RED_LED_PIN, LOW);
  redLedActive = false;
}

void triggerRedLed(uint64_t durationMs = LED_PULSE_MS) {
  digitalWrite(RED_LED_PIN, HIGH);
  redLedActive = true;
  redLedStartMs = monotonicMillis();
  redLedDurationMs = durationMs;

  digitalWrite(GREEN_LED_PIN, LOW);
  greenLedActive = false;
}

void triggerBoundedRedNotice(uint64_t beepMs) {
  const uint64_t now = monotonicMillis();
  if (hasDenyNotice && (now - lastDenyNoticeMs) < smartlock::DENY_CADENCE_MS) {
    return;
  }
  hasDenyNotice = true;
  lastDenyNoticeMs = now;
  beep(beepMs);
  triggerRedLed();
}

void handleOutputs() {
  const uint64_t now = monotonicMillis();
  if (buzzerActive && (now - buzzerStartMs) >= buzzerDurationMs) {
    digitalWrite(BUZZER_PIN, LOW);
    buzzerActive = false;
  }
  if (greenLedActive && (now - greenLedStartMs) >= greenLedDurationMs) {
    digitalWrite(GREEN_LED_PIN, LOW);
    greenLedActive = false;
  }
  if (redLedActive && (now - redLedStartMs) >= redLedDurationMs) {
    digitalWrite(RED_LED_PIN, LOW);
    redLedActive = false;
  }
}

// ================= 6. OFFLINE EVENT QUEUE =================
void enqueueEvent(const char* payload) {
  if (payload == nullptr || payload[0] == '\0') {
    return;
  }
  if (queueCount == MAX_EVENT_QUEUE) {
    queueHead = (queueHead + 1) % MAX_EVENT_QUEUE;
    queueCount--;
  }
  snprintf(eventQueue[queueTail], MAX_PAYLOAD_JSON_BYTES, "%s", payload);
  queueTail = (queueTail + 1) % MAX_EVENT_QUEUE;
  queueCount++;
  Serial.printf("[QUEUE] Buffered offline event (%d/%d)\n", queueCount, MAX_EVENT_QUEUE);
}

void flushEventQueue() {
  if (!mqtt.connected() || queueCount == 0) {
    return;
  }

  Serial.printf("[QUEUE] Flushing %d buffered event(s)...\n", queueCount);
  while (queueCount > 0 && mqtt.connected()) {
    if (mqtt.publish(TOPIC_EVENTS, eventQueue[queueHead], false)) {
      queueHead = (queueHead + 1) % MAX_EVENT_QUEUE;
      queueCount--;
      mqtt.loop();
    } else {
      Serial.println("[QUEUE] Flush paused; will retry on next connect.");
      break;
    }
  }
}

// ================= 7. MQTT PUBLISH HELPERS =================
bool publishAvailability(bool online) {
  JsonDocument doc;
  doc["v"]          = smartlock::PROTOCOL_VERSION;
  doc["device_id"]  = DEVICE_ID;
  doc["session_id"] = currentSessionId;
  doc["online"]     = online;

  char buffer[192];
  const size_t written = serializeJson(doc, buffer, sizeof(buffer));
  if (written == 0 || written >= sizeof(buffer)) {
    return false;
  }
  return mqtt.publish(TOPIC_AVAILABILITY, buffer, true);
}

void publishTelemetry(const char* source) {
  if (!mqtt.connected()) {
    return;
  }

  const uint64_t nowMs = monotonicMillis();
  const char* lockStr  = lockStateStr(isLocked);

  JsonDocument doc;
  doc["v"]               = smartlock::PROTOCOL_VERSION;
  doc["device_id"]       = DEVICE_ID;
  doc["session_id"]      = currentSessionId;
  doc["uptime_ms"]       = nowMs;
  doc["uptime_sec"]      = nowMs / 1000ULL;
  doc["door_state"]      = doorStateStr(reedStableClosed);
  doc["lock_state"]      = lockStr;
  doc["actuator_target"] = lockStr;
  doc["source"]          = (source != nullptr && source[0] != '\0') ? source : "heartbeat";

  char buffer[MAX_PAYLOAD_JSON_BYTES];
  const size_t written = serializeJson(doc, buffer, sizeof(buffer));
  if (written == 0 || written >= sizeof(buffer)) {
    Serial.println("[MQTT -> Telemetry] Serialization overflow");
    return;
  }

  // Telemetry is strictly non-retained.
  if (mqtt.publish(TOPIC_TELEMETRY, buffer, false)) {
    Serial.printf("[MQTT -> Telemetry] %s\n", buffer);
  } else {
    Serial.println("[MQTT -> Telemetry] Publish failed");
  }
}

void publishEvent(const char* eventType,
                  const char* detail,
                  const char* source,
                  const char* uid = nullptr) {
  const uint64_t nowMs = monotonicMillis();
  ++eventCounter;

  char eventId[smartlock::SESSION_ID_LEN + 24];
  snprintf(eventId, sizeof(eventId), "%s-%06" PRIu64, currentSessionId, eventCounter);

  JsonDocument doc;
  doc["v"]                = smartlock::PROTOCOL_VERSION;
  doc["device_id"]        = DEVICE_ID;
  doc["session_id"]       = currentSessionId;
  doc["event_id"]         = eventId;
  doc["uptime_ms"]        = nowMs;
  doc["door_state"]       = doorStateStr(reedStableClosed);
  doc["lock_state"]       = lockStateStr(isLocked);
  doc["event"]            = eventType;
  doc["detail"]           = detail;
  doc["source"]           = source;
  doc["event_uptime_sec"] = nowMs / 1000ULL;
  doc["buffered"]         = false;
  if (uid != nullptr && uid[0] != '\0') {
    doc["uid"] = uid;
  }

  char buffer[MAX_PAYLOAD_JSON_BYTES];
  const size_t written = serializeJson(doc, buffer, sizeof(buffer));
  if (written == 0 || written >= sizeof(buffer)) {
    Serial.println("[MQTT -> Event] Serialization overflow");
    return;
  }

  if (mqtt.connected() && mqtt.publish(TOPIC_EVENTS, buffer, false)) {
    Serial.printf("[MQTT -> Event] %s\n", buffer);
    return;
  }

  // Persist original session_id, event_id, and uptime across RAM retry.
  doc["buffered"] = true;
  const size_t bufferedWritten = serializeJson(doc, buffer, sizeof(buffer));
  if (bufferedWritten > 0 && bufferedWritten < sizeof(buffer)) {
    enqueueEvent(buffer);
  }
}

void publishAck(const char* requestId,
                const char* command,
                const char* source,
                const char* status,
                const char* reason) {
  if (!mqtt.connected() || !smartlock::validRequestId(requestId)) {
    return;
  }

  const uint64_t nowMs = monotonicMillis();
  const char* lockStr  = lockStateStr(isLocked);

  JsonDocument doc;
  doc["v"]               = smartlock::PROTOCOL_VERSION;
  doc["device_id"]       = DEVICE_ID;
  doc["session_id"]      = currentSessionId;
  doc["request_id"]      = requestId;
  doc["command"]         = command;
  doc["source"]          = source;
  doc["status"]          = status;
  doc["reason"]          = reason;
  doc["uptime_ms"]       = nowMs;
  doc["door_state"]      = doorStateStr(reedStableClosed);
  doc["lock_state"]      = lockStr;
  doc["actuator_target"] = lockStr;

  char buffer[MAX_PAYLOAD_JSON_BYTES];
  const size_t written = serializeJson(doc, buffer, sizeof(buffer));
  if (written == 0 || written >= sizeof(buffer)) {
    Serial.println("[MQTT -> ACK] Serialization overflow");
    return;
  }

  // ACK is strictly non-retained.
  if (mqtt.publish(TOPIC_ACK, buffer, false)) {
    Serial.printf("[MQTT -> ACK] %s\n", buffer);
  } else {
    Serial.println("[MQTT -> ACK] Publish failed");
  }
}

// ================= 8. CANONICAL V1 COMMAND HANDLER =================
void mqttCallback(char* topic, byte* payload, unsigned int length) {
  if (topic == nullptr || strcmp(topic, TOPIC_COMMAND) != 0) {
    return;
  }

  if (payload == nullptr || length == 0 || length >= MAX_COMMAND_FRAME_BYTES) {
    Serial.printf("[MQTT <- Command] Dropped invalid frame size (%u)\n", length);
    return;
  }

  char frame[MAX_COMMAND_FRAME_BYTES];
  memcpy(frame, payload, length);
  frame[length] = '\0';

  JsonDocument doc;
  const DeserializationError err = deserializeJson(doc, frame, length);
  if (err != DeserializationError::Ok || !doc.is<JsonObject>()) {
    Serial.println("[MQTT <- Command] Dropped malformed JSON (no ACK)");
    return;
  }

  // ACK only when safe to correlate a parsed valid request_id.
  if (!doc["request_id"].is<const char*>()) {
    Serial.println("[MQTT <- Command] Dropped missing request_id (no ACK)");
    return;
  }
  const char* requestId = doc["request_id"].as<const char*>();
  if (!smartlock::validRequestId(requestId)) {
    Serial.println("[MQTT <- Command] Dropped invalid request_id (no ACK)");
    return;
  }

  const char* rawCommand = doc["command"].is<const char*>() ? doc["command"].as<const char*>() : "";
  const char* rawSource  = doc["source"].is<const char*>() ? doc["source"].as<const char*>() : "";
  const char* ackCommand = (rawCommand[0] != '\0' && strlen(rawCommand) <= 16) ? rawCommand : "INVALID";
  const char* ackSource  = (rawSource[0] != '\0' && strlen(rawSource) <= 16) ? rawSource : "unknown";

  // Reject legacy action-only / hybrid payloads.
  if (!doc["action"].isNull()) {
    publishAck(requestId, ackCommand, ackSource, "REJECTED", "invalid_payload");
    return;
  }

  // Require exact v: 1.
  if (doc["v"].is<bool>() || !doc["v"].is<int>() ||
      doc["v"].as<int>() != smartlock::PROTOCOL_VERSION) {
    publishAck(requestId, ackCommand, ackSource, "REJECTED", "invalid_version");
    return;
  }

  // Require strict canonical v1 fields and numeric types.
  if (!doc["command"].is<const char*>() ||
      !doc["source"].is<const char*>() ||
      !doc["session_id"].is<const char*>() ||
      doc["issued_uptime_ms"].is<bool>() || !doc["issued_uptime_ms"].is<uint64_t>() ||
      doc["expires_uptime_ms"].is<bool>() || !doc["expires_uptime_ms"].is<uint64_t>()) {
    publishAck(requestId, ackCommand, ackSource, "REJECTED", "invalid_payload");
    return;
  }

  const smartlock::Command cmd = smartlock::parseCommand(rawCommand);
  const char* sessionId        = doc["session_id"].as<const char*>();
  const uint64_t issuedMs      = doc["issued_uptime_ms"].as<uint64_t>();
  const uint64_t expiresMs     = doc["expires_uptime_ms"].as<uint64_t>();
  const uint64_t nowMs         = monotonicMillis();

  if (!smartlock::validSessionId(sessionId) || strcmp(sessionId, currentSessionId) != 0) {
    publishAck(requestId, ackCommand, ackSource, "REJECTED",
               smartlock::decisionReason(smartlock::Decision::SessionMismatch));
    return;
  }

  // Repeated request never moves the servo twice.
  if (servoReplayCache.contains(requestId) || denyReplayCache.contains(requestId)) {
    publishAck(requestId, ackCommand, ackSource, "REJECTED", "duplicate");
    return;
  }

  const bool doorClosedNow = reedStableClosed && isDoorClosedRaw();
  const bool servoCoolingDown =
      hasAcceptedServoCmd && (nowMs - lastAcceptedServoCmdMs) < smartlock::SERVO_COOLDOWN_MS;

  const smartlock::Decision decision = smartlock::checkCommand(cmd,
                                                               rawSource,
                                                               sessionId,
                                                               currentSessionId,
                                                               issuedMs,
                                                               expiresMs,
                                                               nowMs,
                                                               doorClosedNow,
                                                               servoCoolingDown);

  if (decision != smartlock::Decision::Accept) {
    if (decision == smartlock::Decision::DoorOpen) {
      triggerBoundedRedNotice(200);
      publishEvent(cmd == smartlock::Command::Lock ? "lock_rejected_door_open"
                                                   : "unlock_rejected_door_open",
                   "Cua dang mo, chan thao tac servo",
                   rawSource);
    }
    publishAck(requestId, ackCommand, ackSource, "REJECTED", smartlock::decisionReason(decision));
    return;
  }

  if (cmd == smartlock::Command::Deny) {
    if (hasDenyNotice && (nowMs - lastDenyNoticeMs) < smartlock::DENY_CADENCE_MS) {
      publishAck(requestId, ackCommand, ackSource, "REJECTED", "cooldown");
      return;
    }
    if (!denyReplayCache.record(requestId, nowMs, expiresMs, smartlock::DENY_CADENCE_MS)) {
      publishAck(requestId, ackCommand, ackSource, "REJECTED", "replay_cache_full");
      return;
    }
    hasDenyNotice = true;
    lastDenyNoticeMs = nowMs;
    beep(800);
    triggerRedLed();
    publishAck(requestId, ackCommand, ackSource, "EXECUTED", "ok");
    return;
  }

  if (!servoReplayCache.record(requestId, nowMs, expiresMs, smartlock::SERVO_COOLDOWN_MS)) {
    publishAck(requestId, ackCommand, ackSource, "REJECTED", "replay_cache_full");
    return;
  }

  if (cmd == smartlock::Command::Lock) {
    lockServo.write(SERVO_LOCK_ANGLE);
    isLocked = true;
    Serial.printf("[SERVO] Locked (source=%s)\n", rawSource);
  } else {
    lockServo.write(SERVO_UNLOCK_ANGLE);
    isLocked = false;
    triggerGreenLed();
    Serial.printf("[SERVO] Unlocked (source=%s)\n", rawSource);
  }

  lastServoMoveMs = nowMs;
  hasAcceptedServoCmd = true;
  lastAcceptedServoCmdMs = nowMs;
  beep(120);

  publishAck(requestId, ackCommand, ackSource, "EXECUTED", "ok");
  publishTelemetry(rawSource);
}

// ================= 9. NON-BLOCKING WIFI & AUTHENTICATED MQTT =================
void initWiFi() {
  if (!hasWifiCredentials()) {
    wasWifiConnected = false;
    Serial.println("[WiFi] WIFI_SSID not configured; running in offline mode.");
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(false);
  Serial.println("[WiFi] Starting station connection...");
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  const uint64_t startMs = monotonicMillis();
  while (WiFi.status() != WL_CONNECTED && (monotonicMillis() - startMs) < 3000ULL) {
    delay(100);
    handleOutputs();
  }

  if (WiFi.status() == WL_CONNECTED) {
    wasWifiConnected = true;
    Serial.printf("[WiFi] Connected, IP: %s\n", WiFi.localIP().toString().c_str());
  } else {
    wasWifiConnected = false;
    Serial.println("[WiFi] Not connected at boot; continuing non-blocking retries.");
  }
}

void reconnectMQTT() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) {
    return;
  }
  if (!hasValidMqttConfig()) {
    if (!mqttConfigWarned) {
      mqttConfigWarned = true;
      Serial.println("[MQTT] Missing valid private RFC1918 host or MQTT credentials; staying offline.");
    }
    return;
  }

  const uint64_t nowMs = monotonicMillis();
  if (hasMqttRetryAttempt && (nowMs - lastMqttRetryMs) < MQTT_RETRY_INTERVAL_MS) {
    return;
  }
  hasMqttRetryAttempt = true;
  lastMqttRetryMs = nowMs;

  // Generate fresh 32-hex session_id BEFORE configuring MQTT LWT.
  generateFreshSessionId();

  JsonDocument lwtDoc;
  lwtDoc["v"]          = smartlock::PROTOCOL_VERSION;
  lwtDoc["device_id"]  = DEVICE_ID;
  lwtDoc["session_id"] = currentSessionId;
  lwtDoc["online"]     = false;

  char lwtPayload[192];
  const size_t lwtLen = serializeJson(lwtDoc, lwtPayload, sizeof(lwtPayload));
  if (lwtLen == 0 || lwtLen >= sizeof(lwtPayload)) {
    return;
  }

  char clientId[48];
  snprintf(clientId, sizeof(clientId), "%s_%.8s", DEVICE_ID, currentSessionId);

  Serial.printf("[MQTT] Connecting to %s:%d...\n", SMARTLOCK_MQTT_HOST, SMARTLOCK_MQTT_PORT);
  const bool connected = mqtt.connect(clientId,
                                      SMARTLOCK_MQTT_USER,
                                      SMARTLOCK_MQTT_PASSWORD,
                                      TOPIC_AVAILABILITY,
                                      1,
                                      true,
                                      lwtPayload);
  if (!connected) {
    Serial.printf("[MQTT] Connect failed (rc=%d), retrying later.\n", mqtt.state());
    return;
  }

  servoReplayCache.clear();
  denyReplayCache.clear();

  if (!mqtt.subscribe(TOPIC_COMMAND)) {
    Serial.println("[MQTT] Command subscribe failed; disconnecting to retry.");
    mqtt.disconnect();
    return;
  }

  Serial.printf("[MQTT] Connected & subscribed (session=%s)\n", currentSessionId);
  publishAvailability(true);
  flushEventQueue();
  publishTelemetry("reconnect");
  lastTelemetryMs = monotonicMillis();
}

void maintainNetwork() {
  if (!hasWifiCredentials()) {
    return;
  }

  const uint64_t nowMs = monotonicMillis();
  const bool currentlyConnected = (WiFi.status() == WL_CONNECTED);

  if (!currentlyConnected) {
    if (wasWifiConnected) {
      wasWifiConnected = false;
      Serial.println("[WiFi] Connection lost; scheduling reconnect.");
    }
    if (!hasWifiRetryAttempt || (nowMs - lastWifiRetryMs) >= WIFI_RETRY_INTERVAL_MS) {
      hasWifiRetryAttempt = true;
      lastWifiRetryMs = nowMs;
      Serial.println("[WiFi] Retrying connection...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
    return;
  }

  if (!wasWifiConnected) {
    wasWifiConnected = true;
    Serial.printf("[WiFi] Reconnected, IP: %s\n", WiFi.localIP().toString().c_str());
  }

  if (!mqtt.connected()) {
    reconnectMQTT();
  }
  if (mqtt.connected()) {
    mqtt.loop();
  }
}

// ================= 10. SENSORS (REED, SW-420, RC522) =================
void processReedSwitch() {
  const uint64_t nowMs = monotonicMillis();
  const bool currentClosed = isDoorClosedRaw();

  if (currentClosed != reedRawClosed) {
    reedRawClosed = currentClosed;
    reedLastChangeMs = nowMs;
  }

  if ((nowMs - reedLastChangeMs) >= REED_DEBOUNCE_MS && reedStableClosed != reedRawClosed) {
    reedStableClosed = reedRawClosed;
    Serial.printf("[REED] Door state changed: %s\n", doorStateStr(reedStableClosed));

    publishEvent("door_changed",
                 reedStableClosed ? "Cua da dong" : "Cua da mo",
                 "reed_sensor");

    if (!reedStableClosed && isLocked) {
      Serial.println("[ALARM] Forced entry detected while locked!");
      beep(2000);
      triggerRedLed();
      publishEvent("forced_entry", "Cua mo khi chot dang khoa", "reed_sensor");
    }

    publishTelemetry("reed_sensor");
  }
}

void processVibrationSensor() {
  const uint64_t nowMs = monotonicMillis();
  if ((nowMs - lastServoMoveMs) <= SW420_SERVO_IGNORE_MS) {
    return;
  }
  if (digitalRead(SW420_PIN) != HIGH) {
    return;
  }
  if (hasVibAlert && (nowMs - lastVibAlertMs) <= SW420_ALERT_COOLDOWN_MS) {
    return;
  }

  hasVibAlert = true;
  lastVibAlertMs = nowMs;
  Serial.println("[ALARM] Tamper vibration detected!");
  beep(1000);
  triggerRedLed();
  publishEvent("tamper_vibration", "Phat hien rung dong tai cua", "sw420_sensor");
}

void processRfidReader() {
  if (!rfid.PICC_IsNewCardPresent() || !rfid.PICC_ReadCardSerial()) {
    return;
  }

  char uidBuf[32];
  size_t pos = 0;
  for (byte i = 0; i < rfid.uid.size && (pos + 2) < sizeof(uidBuf); ++i) {
    snprintf(uidBuf + pos, sizeof(uidBuf) - pos, "%02X", rfid.uid.uidByte[i]);
    pos += 2;
  }
  uidBuf[pos] = '\0';

  Serial.printf("[RFID] Card scanned UID: %s\n", uidBuf);

  if (mqtt.connected()) {
    beep(80);
    publishEvent("rfid_scan",
                 "Gui UID len may chu xac thuc",
                 "rfid_reader",
                 uidBuf);
  } else {
    // No offline RFID bypass: all authorization is server-side.
    Serial.println("[RFID] MQTT disconnected -> access denied offline");
    beep(800);
    triggerRedLed();
    publishEvent("rfid_denied_offline",
                 "Mat ket noi MQTT, tu choi truy cap RFID",
                 "rfid_reader",
                 uidBuf);
  }

  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();
}

// ================= 11. SETUP & MAIN LOOP =================
void setup() {
  Serial.begin(115200);

  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(GREEN_LED_PIN, OUTPUT);
  pinMode(RED_LED_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  digitalWrite(GREEN_LED_PIN, LOW);
  digitalWrite(RED_LED_PIN, LOW);

  pinMode(SW420_PIN, INPUT);
  pinMode(REED_PIN, INPUT_PULLUP);

  lockServo.setPeriodHertz(50);
  lockServo.attach(SERVO_PIN, 500, 2400);

  reedRawClosed = isDoorClosedRaw();
  reedStableClosed = reedRawClosed;
  reedLastChangeMs = monotonicMillis();

  if (reedStableClosed) {
    lockServo.write(SERVO_LOCK_ANGLE);
    isLocked = true;
    Serial.println("[BOOT] Door closed -> locked by default.");
  } else {
    lockServo.write(SERVO_UNLOCK_ANGLE);
    isLocked = false;
    Serial.println("[BOOT] Door open -> keeping latch unlocked.");
  }
  lastServoMoveMs = monotonicMillis();

  SPI.begin();
  rfid.PCD_Init();

  generateFreshSessionId();
  initWiFi();

  mqtt.setBufferSize(MQTT_BUFFER_SIZE);
  mqtt.setKeepAlive(20);
  mqtt.setSocketTimeout(2);
  mqtt.setCallback(mqttCallback);

  if (hasValidMqttConfig()) {
    mqtt.setServer(SMARTLOCK_MQTT_HOST, SMARTLOCK_MQTT_PORT);
    reconnectMQTT();
  } else {
    mqttConfigWarned = true;
    Serial.println("[MQTT] Private RFC1918 broker & credentials not configured; running offline.");
  }
}

void loop() {
  handleOutputs();
  processReedSwitch();
  maintainNetwork();
  processVibrationSensor();
  processRfidReader();

  const uint64_t nowMs = monotonicMillis();
  if (mqtt.connected() && (nowMs - lastTelemetryMs) >= TELEMETRY_INTERVAL_MS) {
    lastTelemetryMs = nowMs;
    publishTelemetry("heartbeat");
  }
}
