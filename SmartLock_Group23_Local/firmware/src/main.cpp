#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ESP32Servo.h>
#include <ArduinoJson.h>

// ===== WIFI =====
const char* ssid = "Wokwi-GUEST";
const char* password = "";

// ===== MQTT =====
const char* mqtt_server = "test.mosquitto.org";
const int mqtt_port = 1883;

const char* topicStatus =
  "smartlock/group23/duong2026/demo/status";

const char* topicAvailability =
  "smartlock/group23/duong2026/demo/availability";

const char* topicCommand =
  "smartlock/group23/duong2026/demo/cmd";

const char* topicHeartbeat =
  "smartlock/group23/duong2026/demo/heartbeat";

// W05B.5: trang thai cua / servo / chot
const char* topicLockState =
  "smartlock/group23/duong2026/demo/lock_state";

unsigned long lastHeartbeat = 0;

// ===== SERVO =====
const int SERVO_PIN = 25;
const int LOCK_ANGLE = 0;
const int UNLOCK_ANGLE = 90;

// Slide Switch mo phong Reed Switch: chan giua -> GPIO26, chan 1 -> GND
// INPUT_PULLUP: LOW = CLOSED, HIGH = OPEN
const int REED_PIN = 26;
const unsigned long REED_DEBOUNCE_MS = 50;
bool reedRawClosed = false;
bool reedStableClosed = false;
unsigned long reedLastChangeMs = 0;
int lastServoTargetAngle = LOCK_ANGLE;

Servo lockServo;

WiFiClient espClient;
PubSubClient mqtt(espClient);

unsigned long lastSend = 0;

// Gui snapshot rieng, khong suy dien tinh trang chot tu goc servo.
// Topic nay KHONG retain de tranh doc nham trang thai cu sau khi mat ket noi.
void publishLockState(const char* event, const char* requestId = nullptr) {
  if (!mqtt.connected()) return;

  JsonDocument state;
  state["type"] = "lock_state";
  state["source"] = "esp32";
  state["event"] = event;
  if (requestId && requestId[0] != '\0') {
    state["request_id"] = requestId;
  }
  state["servo_target_angle"] = lastServoTargetAngle;
  state["servo_position"] = "NOT_MEASURED";
  state["door_state"] = reedStableClosed ? "CLOSED" : "OPEN";
  state["bolt_state"] = "UNKNOWN";

  String json;
  serializeJson(state, json);
  bool sent = mqtt.publish(topicLockState, json.c_str(), false);
  Serial.print("Lock state publish: ");
  Serial.println(sent ? "OK" : "FAILED");
  Serial.println(json);
}

// Chien luoc debounce: xac nhan muc dien duy tri it nhat 50ms.
void processReedSwitch() {
  bool currentClosed = digitalRead(REED_PIN) == LOW;
  if (currentClosed != reedRawClosed) {
    reedRawClosed = currentClosed;
    reedLastChangeMs = millis();
  }
  if ((millis() - reedLastChangeMs) >= REED_DEBOUNCE_MS &&
      reedStableClosed != reedRawClosed) {
    reedStableClosed = reedRawClosed;
    Serial.print("Door: ");
    Serial.println(reedStableClosed ? "CLOSED" : "OPEN");
    publishLockState("DOOR_CHANGED");
  }
}

// ===== NHAN LENH TU NODE-RED =====


void onMqttMessage(char* topic,
                   byte* payload,
                   unsigned int length) {
  if (strcmp(topic, topicCommand) != 0) {
    return;
  }

  String raw = "";

  for (unsigned int i = 0; i < length; i++) {
    raw += (char)payload[i];
  }

  // 1. Đọc lệnh JSON
  JsonDocument doc;
  DeserializationError error = deserializeJson(doc, raw);

  if (error) {
    Serial.println("Invalid JSON");
    return;
  }

  const char* command = doc["command"] | "";
  const char* requestId = doc["request_id"] | "";
  const char* source = doc["source"] | "";

  if (strlen(requestId) == 0 ||
      strlen(requestId) > 64 ||
      strcmp(source, "node-red") != 0) {
    Serial.println("Invalid request");
    return;
  }

  // 2. Xác định lệnh và góc servo
  int targetAngle = -1;

  if (strcmp(command, "UNLOCK") == 0) {
    targetAngle = UNLOCK_ANGLE;
  }
  else if (strcmp(command, "LOCK") == 0) {
    targetAngle = LOCK_ANGLE;
  }
  else {
    Serial.println("Unknown command");
    return;
  }

  // 3. Gui tin hieu dieu khien servo
  lastServoTargetAngle = targetAngle;
  lockServo.write(targetAngle);

  // 4. Tạo ACK chứa cùng request_id
  JsonDocument ack;

  ack["type"] = "ack";
  ack["command"] = command;
  ack["request_id"] = requestId;
  ack["source"] = "esp32";
  ack["status"] = "ACCEPTED";
  ack["servo_target_angle"] = targetAngle;

  String ackJson;
  serializeJson(ack, ackJson);

  // 5. Gửi ACK về Node-RED
  bool sent = mqtt.publish(topicStatus, ackJson.c_str());

  Serial.print("Command: ");
  Serial.println(command);

  Serial.print("Request ID: ");
  Serial.println(requestId);

  Serial.print("Servo target: ");
  Serial.println(targetAngle);

  Serial.print("ACK publish: ");
  Serial.println(sent ? "OK" : "FAILED");

  Serial.println(ackJson);

  // Gui trang thai rieng sau ACK: goc servo MUC TIEU + cua do Reed.
  publishLockState("COMMAND_ACCEPTED", requestId);
}

// ===== KET NOI WIFI =====
void connectWiFi() {
  Serial.println("Connecting to WiFi (Wokwi-GUEST)...");
  const unsigned long started = millis();
  unsigned long lastReport = started;

  // Dung kenh 6 cua Wokwi-GUEST; khong quet tat ca kenh.
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password, 6);

  while (WiFi.status() != WL_CONNECTED) {
    delay(100);
    if (millis() - lastReport >= 1000) {
      lastReport = millis();
      Serial.printf("WiFi waiting: %lu s (status=%d)\n",
                    (millis() - started) / 1000,
                    (int)WiFi.status());
    }
  }
  Serial.printf("WiFi connected in %lu ms (simulated time)\n",
                millis() - started);
  Serial.print("IP: ");
  Serial.println(WiFi.localIP());
}

// ===== KET NOI MQTT =====
void connectMQTT() {
  while (!mqtt.connected()) {
    Serial.print("Connecting to MQTT...");

    const char* clientId = "SmartLock23-Duong2026-ESP32";

    // Thiết lập Last Will:
    // Nếu ESP32 mất kết nối bất thường,
    // Broker sẽ gửi OFFLINE.
    if (mqtt.connect(
          clientId,
          topicAvailability,
          1,
          true,
          "OFFLINE"
        )) {

      Serial.println("MQTT connected!");

      // Đăng ký nhận lệnh LOCK / UNLOCK
      bool subscribed = mqtt.subscribe(topicCommand);

      Serial.println(
        subscribed ? "Subscribed to commands"
                   : "Subscribe failed"
      );

      // Thông báo ESP32 đã ONLINE.
      // true = giữ trạng thái mới nhất tại Broker.
      bool sent = mqtt.publish(
        topicAvailability,
        "ONLINE",
        true
      );

      Serial.println(
        sent ? "ESP32 ONLINE published"
             : "ONLINE publish failed"
      );

      // Dong bo trang thai cua/servo khi vua ket noi hoac reconnect.
      publishLockState("MQTT_CONNECTED");

    } else {
      Serial.print("MQTT failed, state=");
      Serial.println(mqtt.state());
      delay(2000);
    }
  }
}


// ===== KHOI TAO =====
void setup() {
  Serial.begin(115200);

  pinMode(REED_PIN, INPUT_PULLUP);
  reedRawClosed = (digitalRead(REED_PIN) == LOW);
  reedStableClosed = reedRawClosed;
  reedLastChangeMs = millis();
  Serial.print("Initial door: ");
  Serial.println(reedStableClosed ? "CLOSED" : "OPEN");

  lockServo.setPeriodHertz(50);
  lockServo.attach(SERVO_PIN, 500, 2400);

  // Vi tri khoa gia lap ban dau
  lastServoTargetAngle = LOCK_ANGLE;
  lockServo.write(LOCK_ANGLE);

  connectWiFi();

  mqtt.setServer(mqtt_server, mqtt_port);
  mqtt.setKeepAlive(30);  // Truong hop Wokwi chay cham
  mqtt.setBufferSize(512);
  mqtt.setCallback(onMqttMessage);

  connectMQTT();
}

// ===== VONG LAP =====
void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WiFi lost; reconnecting...");
    connectWiFi();
  }
  if (!mqtt.connected()) {
    connectMQTT();
  }

  mqtt.loop();
  processReedSwitch();

  if (millis() - lastSend >= 5000) {
    lastSend = millis();

    mqtt.publish(topicStatus, "ESP32 is running");
  }

  if (mqtt.connected() &&
      millis() - lastHeartbeat >= 5000) {

    lastHeartbeat = millis();

    mqtt.publish(topicHeartbeat, "ALIVE");

    Serial.println("Heartbeat sent");
  }
  delay(10);
}
