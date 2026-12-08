#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <SPI.h>
#include <MFRC522.h>

// ================= 1. CẤU HÌNH MẠNG & MQTT =================
const char* WIFI_SSID     = "Thinh Phat";
const char* WIFI_PASSWORD = "LTHXN.1998";

const char* MQTT_SERVER   = "test.mosquitto.org";
const int   MQTT_PORT     = 1883;
const char* DEVICE_ID     = "esp32_door_01";

const char* TOPIC_TELEMETRY = "smartlock/hoc_duong/esp32_door_01/telemetry";
const char* TOPIC_EVENTS    = "smartlock/hoc_duong/esp32_door_01/events";
const char* TOPIC_COMMAND   = "smartlock/hoc_duong/esp32_door_01/command";

// ================= 2. KHAI BÁO CHÂN PHẦN CỨNG =================
const int SERVO_PIN  = 13;
const int BUZZER_PIN = 25;
const int SW420_PIN  = 26;
const int REED_PIN   = 27;
const int RFID_SS    = 5;
const int RFID_RST   = 22;

// Danh sách thẻ RFID hợp lệ mẫu (thay bằng UID thẻ thật của bạn nếu có)
const String VALID_UID = "A1B2C3D4";

// ================= 3. BIẾN TRẠNG THÁI & ĐỐI TƯỢNG =================
WiFiClient espClient;
PubSubClient mqtt(espClient);
Servo lockServo;
MFRC522 rfid(RFID_SS, RFID_RST);

bool isLocked          = true;
bool lastDoorClosed    = false;
unsigned long lastServoMoveMs = 0; // Chống nhiễu SW-420 lúc servo đang quay
unsigned long lastVibAlertMs  = 0;
unsigned long lastTelemetryMs = 0;

// Buzzer không chặn luồng (Non-blocking)
unsigned long buzzerOffAt = 0;

void beep(int durationMs) {
  digitalWrite(BUZZER_PIN, HIGH);
  buzzerOffAt = millis() + durationMs;
}

void handleBuzzer() {
  if (buzzerOffAt > 0 && millis() >= buzzerOffAt) {
    digitalWrite(BUZZER_PIN, LOW);
    buzzerOffAt = 0;
  }
}

// Kiểm tra trạng thái cửa đóng (LOW = 2 mảnh Reed áp sát nhau)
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

// ================= 5. ĐIỀU KHIỂN CHỐT (CÓ RÀNG BUỘC REED) =================
void setLockState(bool lockAction, const char* source) {
  // Bắt buộc cửa phải đang đóng kín mới cho phép đóng/mở chốt
  if (!isDoorClosed()) {
    Serial.printf("[TU CHOI] Cua dang MO, khong %s chot (nguon: %s)\n",
                  lockAction ? "KHOA" : "MO", source);
    beep(200);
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
    lockServo.write(90);  // Góc mở chốt (đổi thành 180 nếu cơ cấu cần 180 độ)
    isLocked = false;
    Serial.printf("[SERVO] Da MO chot (nguon: %s)\n", source);
  }

  beep(120);
  publishTelemetry(source);
}

// ================= 6. NHẬN LỆNH TỪ MQTT (WEB / SUPABASE) =================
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
  digitalWrite(BUZZER_PIN, LOW);
  pinMode(SW420_PIN, INPUT);
  pinMode(REED_PIN, INPUT_PULLUP);

  lockServo.setPeriodHertz(50);
  lockServo.attach(SERVO_PIN, 500, 2400);

  // Chỉ đưa servo về vị trí khóa lúc khởi động nếu cửa đang đóng kín
  lastDoorClosed = isDoorClosed();
  if (lastDoorClosed) {
    lockServo.write(0);
    isLocked = true;
    Serial.println("[BOOT] Cua dang dong -> Khoa chot mac dinh.");
  } else {
    lockServo.write(90);
    isLocked = false;
    Serial.println("[BOOT] Cua dang mo -> Giu chot mo de tranh va dap.");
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
  handleBuzzer();

  if (WiFi.status() == WL_CONNECTED) {
    if (!mqtt.connected()) {
      reconnectMQTT();
    }
    mqtt.loop();
  }

  // 1. Theo dõi trạng thái đóng/mở của công tắc từ Reed
  bool currentDoorClosed = isDoorClosed();
  if (currentDoorClosed != lastDoorClosed) {
    delay(50); // Chống dội tiếp điểm cơ khí
    currentDoorClosed = isDoorClosed();
    if (currentDoorClosed != lastDoorClosed) {
      lastDoorClosed = currentDoorClosed;
      Serial.printf("[REED] Trang thai cua: %s\n", currentDoorClosed ? "DONG" : "MO");

      // Nếu cửa bất ngờ bị mở trong khi trạng thái vẫn đang khóa -> Báo động cạy cửa
      if (!currentDoorClosed && isLocked) {
        Serial.println("[CANH BAO] Phat hien mo cua trai phep!");
        beep(2000);
        publishEvent("forced_entry", "Cua mo khi chot dang khoa", "reed_sensor");
      } else {
        publishTelemetry("reed_sensor");
      }
    }
  }

  // 2. Đọc cảm biến rung SW-420 (bỏ qua trong 1.5s lúc servo đang quay để tránh báo giả)
  if (millis() - lastServoMoveMs > 1500 && digitalRead(SW420_PIN) == HIGH) {
    if (millis() - lastVibAlertMs > 3000) {
      lastVibAlertMs = millis();
      Serial.println("[CANH BAO] Phat hien rung chan / tac dong manh!");
      beep(1000);
      publishEvent("tamper_vibration", "Phat hien rung dong tai cua", "sw420_sensor");
    }
  }

  // 3. Đọc thẻ RFID thật (nếu đã gắn module RC522)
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
      setLockState(!isLocked, "rfid_reader"); // Đảo trạng thái khóa/mở (chỉ chạy nếu cửa đang đóng)
    } else {
      Serial.println("[RFID] The khong hop le!");
      beep(800);
      publishEvent("rfid_denied", uid.c_str(), "rfid_reader");
    }
    rfid.PICC_HaltA();
  }

  // 4. Giả lập test nhanh qua Serial Monitor (nhập 1, 2, 0 rồi nhấn Enter)
  if (Serial.available()) {
    char cmd = Serial.read();
    if (cmd == '1') {
      publishEvent("rfid_authorized", "SIMULATED_CARD", "serial_test");
      setLockState(false, "serial_test");
    } else if (cmd == '2') {
      setLockState(true, "serial_test");
    } else if (cmd == '0') {
      Serial.println("[Terminal] Gia lap the LA!");
      beep(800);
      publishEvent("rfid_denied", "UNKNOWN_CARD", "serial_test");
    }
  }

  // 5. Gửi nhịp tim trạng thái định kỳ mỗi 30 giây
  if (millis() - lastTelemetryMs > 30000) {
    lastTelemetryMs = millis();
    publishTelemetry("heartbeat");
  }
}