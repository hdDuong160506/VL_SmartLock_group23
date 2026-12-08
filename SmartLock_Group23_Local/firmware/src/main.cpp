#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <SPI.h>
#include <MFRC522.h>

// ================= 1. CẤU HÌNH MẠNG & MQTT =================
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

const String VALID_UID = "A1B2C3D4";
const int LED_PULSE_MS = 2500; // Thời gian sáng của LED xanh và đỏ (2.5 giây)

// ================= 3. BIẾN TRẠNG THÁI & ĐỐI TƯỢNG =================
WiFiClient espClient;
PubSubClient mqtt(espClient);
Servo lockServo;
MFRC522 rfid(RFID_SS, RFID_RST);

bool isLocked                 = true;
bool lastDoorClosed           = false;
unsigned long lastServoMoveMs = 0;
unsigned long lastVibAlertMs  = 0;
unsigned long lastTelemetryMs = 0;

// Điều khiển Buzzer & 2 LED tự tắt sau 2.5 giây (Non-blocking)
unsigned long buzzerOffAt   = 0;
unsigned long greenLedOffAt = 0;
unsigned long redLedOffAt   = 0;

void beep(int durationMs) {
  digitalWrite(BUZZER_PIN, HIGH);
  buzzerOffAt = millis() + durationMs;
}

void triggerGreenLed(int durationMs = LED_PULSE_MS) {
  digitalWrite(GREEN_LED_PIN, HIGH);
  greenLedOffAt = millis() + durationMs;
  // Tắt ngay LED đỏ nếu đang sáng
  digitalWrite(RED_LED_PIN, LOW);
  redLedOffAt = 0;
}

void triggerRedLed(int durationMs = LED_PULSE_MS) {
  digitalWrite(RED_LED_PIN, HIGH);
  redLedOffAt = millis() + durationMs;
  // Tắt ngay LED xanh nếu đang sáng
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
  mqtt.publish(TOPIC_TELEMETRY, buffer, true);
  Serial.printf("[MQTT -> Telemetry] %s\n", buffer);
}

void publishEvent(const char* eventType, const char* detail, const char* source) {
  if (!mqtt.connected()) return;

  JsonDocument doc;
  doc["device_id"]  = DEVICE_ID;
  doc["event"]      = eventType;
  doc["detail"]     = detail;
  doc["door_state"] = isDoorClosed() ? "closed" : "open";
  doc["lock_state"] = isLocked ? "locked" : "unlocked";
  doc["source"]     = source;

  char buffer[256];
  serializeJson(doc, buffer);
  mqtt.publish(TOPIC_EVENTS, buffer);
  Serial.printf("[MQTT -> Event] %s\n", buffer);
}

// ================= 5. ĐIỀU KHIỂN CHỐT & LED TRẠNG THÁI =================
void setLockState(bool lockAction, const char* source) {
  // Bắt buộc cửa phải đang đóng kín mới cho phép thao tác chốt
  if (!isDoorClosed()) {
    Serial.printf("[TU CHOI] Cua dang MO, khong %s chot -> LED Do 2.5s (nguon: %s)\n",
                  lockAction ? "KHOA" : "MO", source);
    beep(200);
    triggerRedLed(); // Sáng LED đỏ 2.5 giây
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
  publishTelemetry(source);
}

// ================= 6. NHẬN LỆNH TỪ MQTT =================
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
    }
  }
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (WIFI_SSID[0] == '\0') {
    Serial.println("[Wi-Fi] WIFI_SSID dang trong. Sao chep firmware/include/wifi_secrets.example.h thanh firmware/include/wifi_secrets.h va dien Wi-Fi. Bo qua Wi-Fi, chay che do Offline...");
    return;
  }
  Serial.print("Dang ket noi Wi-Fi");
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  int tries = 0;
  while (WiFi.status() != WL_CONNECTED && tries < 20) {
    delay(500);
    Serial.print(".");
    tries++;
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\nWi-Fi OK! IP: %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\nChua vao duoc Wi-Fi, chay che do Offline...");
  }
}

void reconnectMQTT() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  String clientId = String(DEVICE_ID) + "_" + String(random(0xffff), HEX);
  if (mqtt.connect(clientId.c_str())) {
    Serial.println("[MQTT] Da ket noi Broker!");
    mqtt.subscribe(TOPIC_COMMAND);
    publishTelemetry("reconnect");
  }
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

  connectWiFi();
  mqtt.setServer(MQTT_SERVER, MQTT_PORT);
  mqtt.setCallback(mqttCallback);
  reconnectMQTT();
}

void loop() {
  handleOutputs();

  if (WiFi.status() == WL_CONNECTED) {
    if (!mqtt.connected()) {
      reconnectMQTT();
    }
    mqtt.loop();
  }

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
        triggerRedLed(); // Sáng LED đỏ 2.5 giây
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
      triggerRedLed(); // Sáng LED đỏ 2.5 giây
      publishEvent("tamper_vibration", "Phat hien rung dong tai cua", "sw420_sensor");
    }
  }

  // 3. Đọc thẻ RFID thật
  if (rfid.PICC_IsNewCardPresent() && rfid.PICC_ReadCardSerial()) {
    String uid = "";
    for (byte i = 0; i < rfid.uid.size; i++) {
      if (rfid.uid.uidByte[i] < 0x10) uid += "0";
      uid += String(rfid.uid.uidByte[i], HEX);
    }
    uid.toUpperCase();
    Serial.printf("[RFID] Quet the UID: %s\n", uid.c_str());

    if (uid == VALID_UID) {
      publishEvent("rfid_authorized", uid.c_str(), "rfid_reader");
      setLockState(!isLocked, "rfid_reader");
    } else {
      Serial.println("[RFID] The khong hop le -> LED Do 2.5s!");
      beep(800);
      triggerRedLed(); // Sáng LED đỏ 2.5 giây
      publishEvent("rfid_denied", uid.c_str(), "rfid_reader");
    }
    rfid.PICC_HaltA();
  }

  // 4. Giả lập test nhanh qua Serial Monitor (1, 2, 0)
  if (Serial.available()) {
    char cmd = Serial.read();
    if (cmd == '1') {
      publishEvent("rfid_authorized", "SIMULATED_CARD", "serial_test");
      setLockState(false, "serial_test");
    } else if (cmd == '2') {
      setLockState(true, "serial_test");
    } else if (cmd == '0') {
      Serial.println("[Terminal] Gia lap the LA -> LED Do 2.5s!");
      beep(800);
      triggerRedLed();
      publishEvent("rfid_denied", "UNKNOWN_CARD", "serial_test");
    }
  }

  // 5. Gửi nhịp tim trạng thái định kỳ mỗi 30 giây
  if (millis() - lastTelemetryMs > 30000) {
    lastTelemetryMs = millis();
    publishTelemetry("heartbeat");
  }
}
