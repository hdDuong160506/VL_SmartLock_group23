#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <SPI.h>
#include <MFRC522.h>

// ================= 1. CẤU HÌNH MẠNG & MQTT =================
// Tạo file firmware/include/wifi_secrets.h từ wifi_secrets.example.h để điền Wi-Fi local.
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

const char* MQTT_SERVER   = "test.mosquitto.org";
const int   MQTT_PORT     = 1883;
const char* DEVICE_ID     = "esp32_door_01";

const char* TOPIC_TELEMETRY = "smartlock/hoc_duong/esp32_door_01/telemetry";
const char* TOPIC_EVENTS    = "smartlock/hoc_duong/esp32_door_01/events";
const char* TOPIC_COMMAND   = "smartlock/hoc_duong/esp32_door_01/command";

// ================= 2. KHAI BÁO CHÂN PHẦN CỨNG =================
const int SERVO_PIN     = 13;
const int BUZZER_PIN    = 25;
const int SW420_PIN     = 26;
const int REED_PIN      = 27;
const int GREEN_LED_PIN = 32; // LED xanh: sáng 2.5s khi mở thành công
const int RED_LED_PIN   = 33; // LED đỏ: sáng 2.5s khi cảnh báo rung / từ chối mở
const int RFID_SS       = 5;
const int RFID_RST      = 22;

// Thẻ dự phòng khẩn cấp chỉ dùng khi mất mạng hoàn toàn (lúc có mạng sẽ check trên Supabase)
const String OFFLINE_FALLBACK_UID = "A1B2C3D4";
const int LED_PULSE_MS            = 2500; // Thời gian sáng của LED xanh và đỏ (2.5 giây)

// ================= 3. BIẾN TRẠNG THÁI & ĐỐI TƯỢNG =================
WiFiClient espClient;
PubSubClient mqtt(espClient);
Servo lockServo;
MFRC522 rfid(RFID_SS, RFID_RST);

bool isLocked                 = true;
bool lastDoorClosed           = false;
bool wasWifiConnected         = false;
unsigned long lastServoMoveMs = 0;
unsigned long lastVibAlertMs  = 0;
unsigned long lastTelemetryMs = 0;
unsigned long lastWifiRetryMs = 0;
unsigned long lastMqttRetryMs = 0;

// Điều khiển Buzzer & 2 LED tự tắt sau 2.5 giây (Non-blocking)
unsigned long buzzerOffAt   = 0;
unsigned long greenLedOffAt = 0;
unsigned long redLedOffAt   = 0;

// ================= HÀNG ĐỢI LƯU TẠM SỰ KIỆN KHI MẤT MQTT =================
const int MAX_EVENT_QUEUE = 10;
String eventQueue[MAX_EVENT_QUEUE];
int queueHead  = 0;
int queueTail  = 0;
int queueCount = 0;

void enqueueEvent(const String& payload) {
  if (queueCount == MAX_EVENT_QUEUE) {
    queueHead = (queueHead + 1) % MAX_EVENT_QUEUE;
    queueCount--;
  }
  eventQueue[queueTail] = payload;
  queueTail = (queueTail + 1) % MAX_EVENT_QUEUE;
  queueCount++;
  Serial.printf("[QUEUE] Da luu tam su kien offline (%d/%d): %s\n",
                queueCount, MAX_EVENT_QUEUE, payload.c_str());
}

void flushEventQueue() {
  if (!mqtt.connected() || queueCount == 0) return;

  Serial.printf("[QUEUE] Dang day bu %d su kien offline len MQTT...\n", queueCount);
  while (queueCount > 0 && mqtt.connected()) {
    String& msg = eventQueue[queueHead];
    if (mqtt.publish(TOPIC_EVENTS, msg.c_str())) {
      Serial.printf("[QUEUE -> MQTT] Da gui bu thanh cong: %s\n", msg.c_str());
      queueHead = (queueHead + 1) % MAX_EVENT_QUEUE;
      queueCount--;
      mqtt.loop();
    } else {
      Serial.println("[QUEUE] Loi gui bu, tam dung de thu lai sau.");
      break;
    }
  }
}

// ================= HÀM ĐIỀU KHIỂN OUTPUT CƠ BẢN =================
void beep(int durationMs) {
  digitalWrite(BUZZER_PIN, HIGH);
  buzzerOffAt = millis() + durationMs;
}

void triggerGreenLed(int durationMs = LED_PULSE_MS) {
  digitalWrite(GREEN_LED_PIN, HIGH);
  greenLedOffAt = millis() + durationMs;
  digitalWrite(RED_LED_PIN, LOW);
  redLedOffAt = 0;
}

void triggerRedLed(int durationMs = LED_PULSE_MS) {
  digitalWrite(RED_LED_PIN, HIGH);
  redLedOffAt = millis() + durationMs;
  digitalWrite(GREEN_LED_PIN, LOW);
  greenLedOffAt = 0;
}

void handleOutputs() {
  unsigned long now = millis();
  if (buzzerOffAt > 0 && now >= buzzerOffAt) {
    digitalWrite(BUZZER_PIN, LOW);
    buzzerOffAt = 0;
  }
  if (greenLedOffAt > 0 && now >= greenLedOffAt) {
    digitalWrite(GREEN_LED_PIN, LOW);
    greenLedOffAt = 0;
  }
  if (redLedOffAt > 0 && now >= redLedOffAt) {
    digitalWrite(RED_LED_PIN, LOW);
    redLedOffAt = 0;
  }
}

bool isDoorClosed() {
  return digitalRead(REED_PIN) == LOW;
}

// ================= 4. GỬI DỮ LIỆU LÊN MQTT =================
void publishTelemetry(const char* source) {
  if (!mqtt.connected()) return;

  JsonDocument doc;
  doc["device_id"]  = DEVICE_ID;
  doc["lock_state"] = isLocked ? "locked" : "unlocked";
  doc["door_state"] = isDoorClosed() ? "closed" : "open";
  doc["source"]     = source;
  doc["uptime_sec"] = millis() / 1000;

  char buffer[256];
  serializeJson(doc, buffer);
  if (mqtt.publish(TOPIC_TELEMETRY, buffer, true)) {
    Serial.printf("[MQTT -> Telemetry] %s\n", buffer);
  } else {
    Serial.printf("[MQTT -> Telemetry FAIL] %s\n", buffer);
  }
}

void publishEvent(const char* eventType, const char* detail, const char* source, const char* uid = "") {
  JsonDocument doc;
  doc["device_id"]        = DEVICE_ID;
  doc["event"]            = eventType;
  doc["detail"]           = detail;
  doc["door_state"]       = isDoorClosed() ? "closed" : "open";
  doc["lock_state"]       = isLocked ? "locked" : "unlocked";
  doc["source"]           = source;
  doc["event_uptime_sec"] = millis() / 1000;
  if (uid != nullptr && strlen(uid) > 0) {
    doc["uid"] = uid;
  }

  char buffer[300];
  serializeJson(doc, buffer);

  if (mqtt.connected() && mqtt.publish(TOPIC_EVENTS, buffer)) {
    Serial.printf("[MQTT -> Event] %s\n", buffer);
  } else {
    doc["buffered"] = true;
    serializeJson(doc, buffer);
    enqueueEvent(String(buffer));
  }
}

// ================= 5. ĐIỀU KHIỂN CHỐT & LED TRẠNG THÁI =================
void setLockState(bool lockAction, const char* source) {
  // Bắt buộc cửa phải đang đóng kín (Reed CLOSED) mới cho phép thao tác chốt
  if (!isDoorClosed()) {
    Serial.printf("[TU CHOI] Cua dang MO, khong %s chot -> LED Do 2.5s (nguon: %s)\n",
                  lockAction ? "KHOA" : "MO", source);
    beep(200);
    triggerRedLed();
    publishEvent(lockAction ? "lock_rejected_door_open" : "unlock_rejected_door_open",
                 "Cua dang mo, chan thao tac servo", source);
    return;
  }

  lastServoMoveMs = millis();
  if (lockAction) {
    lockServo.write(0);   // Góc khóa chốt
    isLocked = true;
    Serial.printf("[SERVO] Da KHOA chot (nguon: %s)\n", source);
  } else {
    lockServo.write(90);  // Góc mở chốt
    isLocked = false;
    triggerGreenLed();    // Sáng LED xanh 2.5 giây khi mở chốt thành công
    Serial.printf("[SERVO] Da MO chot thanh cong -> LED Xanh 2.5s (nguon: %s)\n", source);
  }

  beep(120);
  // Gửi ngay telemetry với source = "web_command" để Node-RED đối chiếu xong trong < 8s
  publishTelemetry(source);
}

// ================= 6. NHẬN LỆNH TỪ NODE-RED / SUPABASE QUA MQTT =================
void mqttCallback(char* topic, byte* payload, unsigned int length) {
  String msg;
  for (unsigned int i = 0; i < length; i++) {
    msg += (char)payload[i];
  }
  Serial.printf("[MQTT <- Command] %s\n", msg.c_str());

  JsonDocument doc;
  if (deserializeJson(doc, msg) == DeserializationError::Ok) {
    const char* action = doc["action"] | "";

    if (strcmp(action, "unlock") == 0) {
      setLockState(false, "web_command");
    } else if (strcmp(action, "lock") == 0) {
      setLockState(true, "web_command");
    } else if (strcmp(action, "deny") == 0) {
      // Lệnh từ chối khi Node-RED đối chiếu thẻ RFID trên Supabase không hợp lệ
      Serial.println("[MQTT <- Command] Tu choi truy cap RFID -> LED Do 2.5s!");
      beep(800);
      triggerRedLed();
    }
  }
}

bool hasWifiCredentials() {
  return strlen(WIFI_SSID) > 0;
}

void initWiFi() {
  if (!hasWifiCredentials()) {
    wasWifiConnected = false;
    Serial.println("[WiFi] Chua cau hinh WIFI_SSID trong firmware/include/wifi_secrets.h.");
    Serial.println("[WiFi] Sao chep wifi_secrets.example.h -> wifi_secrets.h va dien Wi-Fi local. Dang chay che do Offline.");
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(false);
  Serial.print("[WiFi] Dang ket noi lan dau");
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  int tries = 0;
  while (WiFi.status() != WL_CONNECTED && tries < 10) {
    delay(500);
    Serial.print(".");
    tries++;
  }

  if (WiFi.status() == WL_CONNECTED) {
    wasWifiConnected = true;
    Serial.printf("\n[WiFi] Ket noi OK! IP: %s\n", WiFi.localIP().toString().c_str());
  } else {
    wasWifiConnected = false;
    Serial.println("\n[WiFi] Chua co mang luc khoi dong -> Chay Offline va se tu dong ket noi lai...");
  }
}

void reconnectMQTT() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  if (millis() - lastMqttRetryMs < 3000) return;
  lastMqttRetryMs = millis();

  Serial.println("[MQTT] Dang ket noi Broker...");
  String clientId = String(DEVICE_ID) + "_" + String(random(0xffff), HEX);
  if (mqtt.connect(clientId.c_str())) {
    Serial.println("[MQTT] Da ket noi Broker thanh cong!");
    mqtt.subscribe(TOPIC_COMMAND);
    flushEventQueue();
    publishTelemetry("reconnect");
  } else {
    Serial.printf("[MQTT] Ket noi that bai (rc=%d), thu lai sau 3s...\n", mqtt.state());
  }
}

void maintainNetwork() {
  if (!hasWifiCredentials()) return;

  bool currentlyConnected = (WiFi.status() == WL_CONNECTED);

  if (!currentlyConnected) {
    if (wasWifiConnected) {
      wasWifiConnected = false;
      Serial.println("[WiFi] CANH BAO: Da mat ket noi Wi-Fi!");
    }
    if (millis() - lastWifiRetryMs >= 5000) {
      lastWifiRetryMs = millis();
      Serial.println("[WiFi] Dang thu ket noi lai Wi-Fi...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
    return;
  }

  if (!wasWifiConnected) {
    wasWifiConnected = true;
    Serial.printf("[WiFi] Da ket noi lai thanh cong! IP: %s\n", WiFi.localIP().toString().c_str());
  }

  if (!mqtt.connected()) {
    reconnectMQTT();
  }
  mqtt.loop();
}

// ================= 7. KHỞI TẠO & VÒNG LẶP CHÍNH =================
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

  lastDoorClosed = isDoorClosed();
  if (lastDoorClosed) {
    lockServo.write(0);
    isLocked = true;
    Serial.println("[BOOT] Cua dang dong -> Khoa chot mac dinh.");
  } else {
    lockServo.write(90);
    isLocked = false;
    Serial.println("[BOOT] Cua dang mo -> Giu chot mo.");
  }
  lastServoMoveMs = millis();

  SPI.begin();
  rfid.PCD_Init();

  initWiFi();
  mqtt.setServer(MQTT_SERVER, MQTT_PORT);
  mqtt.setCallback(mqttCallback);
  mqtt.setBufferSize(512);
  reconnectMQTT();
}

void loop() {
  handleOutputs();
  maintainNetwork();

  // 1. Theo dõi trạng thái đóng/mở của công tắc từ Reed
  bool currentDoorClosed = isDoorClosed();
  if (currentDoorClosed != lastDoorClosed) {
    delay(50);
    currentDoorClosed = isDoorClosed();
    if (currentDoorClosed != lastDoorClosed) {
      lastDoorClosed = currentDoorClosed;
      Serial.printf("[REED] Trang thai cua: %s\n", currentDoorClosed ? "DONG" : "MO");

      if (!currentDoorClosed && isLocked) {
        Serial.println("[CANH BAO] Phat hien mo cua trai phep -> LED Do 2.5s!");
        beep(2000);
        triggerRedLed();
        publishEvent("forced_entry", "Cua mo khi chot dang khoa", "reed_sensor");
        publishTelemetry("reed_sensor");
      } else {
        publishTelemetry("reed_sensor");
      }
    }
  }

  // 2. Đọc cảm biến rung SW-420
  if (millis() - lastServoMoveMs > 1500 && digitalRead(SW420_PIN) == HIGH) {
    if (millis() - lastVibAlertMs > 3000) {
      lastVibAlertMs = millis();
      Serial.println("[CANH BAO] Phat hien rung chan -> LED Do 2.5s!");
      beep(1000);
      triggerRedLed();
      publishEvent("tamper_vibration", "Phat hien rung dong tai cua", "sw420_sensor");
    }
  }

  // 3. Đọc thẻ RFID thật -> Gửi UID lên Node-RED để xác thực qua Supabase
  if (rfid.PICC_IsNewCardPresent() && rfid.PICC_ReadCardSerial()) {
    String uid = "";
    for (byte i = 0; i < rfid.uid.size; i++) {
      if (rfid.uid.uidByte[i] < 0x10) uid += "0";
      uid += String(rfid.uid.uidByte[i], HEX);
    }
    uid.toUpperCase();
    Serial.printf("[RFID] Quet the UID: %s\n", uid.c_str());

    if (mqtt.connected()) {
      // Kêu bíp ngắn báo đã nhận diện thẻ và gửi sự kiện rfid_scan lên Node-RED kiểm tra Supabase
      beep(80);
      publishEvent("rfid_scan", "Gui UID len Node-RED xac thuc Supabase", "rfid_reader", uid.c_str());
    } else {
      // Chế độ dự phòng khi mất kết nối mạng hoàn toàn
      if (uid == OFFLINE_FALLBACK_UID) {
        Serial.println("[RFID Offline] Dung the du phong khan cap!");
        publishEvent("rfid_offline_fallback", uid.c_str(), "rfid_reader", uid.c_str());
        setLockState(!isLocked, "rfid_reader");
      } else {
        Serial.println("[RFID Offline] Mat mang & the khong phai the du phong -> Tu choi!");
        beep(800);
        triggerRedLed();
        publishEvent("rfid_denied_offline", uid.c_str(), "rfid_reader", uid.c_str());
      }
    }

    rfid.PICC_HaltA();
    rfid.PCD_StopCrypto1();
  }

  // 4. Gửi nhịp tim trạng thái định kỳ mỗi 30 giây (giữ Watchdog 60s trên Node-RED)
  if (millis() - lastTelemetryMs > 30000) {
    lastTelemetryMs = millis();
    publishTelemetry("heartbeat");
  }
}
