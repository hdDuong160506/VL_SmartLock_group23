const REAL_BASE = "smartlock/hoc_duong/esp32_door_01";
const AVAILABILITY_TOPIC = REAL_BASE + "/availability";
const TELEMETRY_TOPIC = REAL_BASE + "/telemetry";
const ACK_TOPIC = REAL_BASE + "/ack";
const EVENTS_TOPIC = REAL_BASE + "/events";
const TICK_TOPIC = "__tick";
const REAL_DEVICE_ID = "esp32_door_01";

const ACK_TIMEOUT_MS = 8000;
const WATCHDOG_TIMEOUT_MS = 35000;
const MAX_LOGS = 30;
const MAX_SEEN_ACKS = 64;
const SEEN_ACKS_KEY = "sl23_seen_ack_keys";

const SESSION_ID_RE = /^[0-9a-f]{32}$/;
const REQUEST_ID_RE = /^[0-9a-f]{24,32}$/;
const VALID_TELEMETRY_SOURCES = new Set([
  "reconnect",
  "heartbeat",
  "reed_sensor",
  "web",
  "rfid",
  "face"
]);
const VALID_COMMANDS = new Set(["LOCK", "UNLOCK", "DENY"]);
const VALID_ACK_SOURCES = new Set(["web", "rfid", "face"]);
const VALID_ACK_STATUSES = new Set(["EXECUTED", "REJECTED"]);

const now = typeof Date.now === "function" ? Date.now() : new Date().getTime();

function createDefaultState() {
  return {
    protocolVersion: 1,
    deviceId: REAL_DEVICE_ID,
    deviceMode: "real",
    online: false,
    availability: "UNKNOWN",
    brokerOnline: false,
    telemetryReady: false,
    sessionId: null,
    lastHeartbeatTs: null,
    lastTelemetryTs: null,
    lastTelemetryUptimeMs: null,
    lastTelemetrySource: null,
    door: "UNKNOWN",
    actuatorTarget: "UNKNOWN",
    lockState: "UNKNOWN",
    servoMeasured: "NOT_MEASURED",
    bolt: "UNKNOWN",
    pending: null,
    lastCommand: null,
    lastAck: null,
    lastAcceptedCommandAt: null,
    lastResult: "Chưa kết nối ESP32 (esp32_door_01)",
    lastRoundtrip: null,
    updatedAt: null,
    logs: []
  };
}

let s = flow.get("sl23_dashboard_state");
if (!s || typeof s !== "object" || Array.isArray(s)) {
  s = createDefaultState();
} else {
  const def = createDefaultState();
  s.protocolVersion = 1;
  s.deviceId = REAL_DEVICE_ID;
  s.deviceMode = "real";
  if (typeof s.online !== "boolean") s.online = false;
  if (typeof s.availability !== "string") s.availability = def.availability;
  if (typeof s.brokerOnline !== "boolean") s.brokerOnline = false;
  if (typeof s.telemetryReady !== "boolean") s.telemetryReady = false;
  if (typeof s.sessionId !== "string" || !SESSION_ID_RE.test(s.sessionId)) s.sessionId = null;
  if (s.lastHeartbeatTs !== null && !Number.isFinite(s.lastHeartbeatTs)) s.lastHeartbeatTs = null;
  if (s.lastTelemetryTs !== null && !Number.isFinite(s.lastTelemetryTs)) s.lastTelemetryTs = s.lastHeartbeatTs;
  if (
    s.lastTelemetryUptimeMs !== null &&
    (!Number.isSafeInteger(s.lastTelemetryUptimeMs) || s.lastTelemetryUptimeMs < 0)
  ) {
    s.lastTelemetryUptimeMs = null;
  }
  if (s.lastTelemetrySource === undefined) s.lastTelemetrySource = null;
  if (s.door !== "CLOSED" && s.door !== "OPEN" && s.door !== "UNKNOWN") s.door = "UNKNOWN";
  if (s.actuatorTarget !== "LOCKED" && s.actuatorTarget !== "UNLOCKED" && s.actuatorTarget !== "UNKNOWN") {
    s.actuatorTarget = "UNKNOWN";
  }
  if (s.lockState !== "LOCKED" && s.lockState !== "UNLOCKED" && s.lockState !== "UNKNOWN") {
    s.lockState = "UNKNOWN";
  }
  s.servoMeasured = "NOT_MEASURED";
  s.bolt = "UNKNOWN";
  if (s.lastCommand === undefined) s.lastCommand = null;
  if (s.lastAck === undefined) s.lastAck = null;
  if (s.lastAcceptedCommandAt === undefined) s.lastAcceptedCommandAt = null;
  if (s.lastRoundtrip === undefined) s.lastRoundtrip = null;
  if (!Array.isArray(s.logs)) s.logs = [];
}

function readContext(key) {
  if (typeof context !== "undefined" && context !== null && typeof context.get === "function") {
    return context.get(key);
  }
  return flow.get(key);
}

function writeContext(key, value) {
  if (typeof context !== "undefined" && context !== null && typeof context.set === "function") {
    context.set(key, value);
    return;
  }
  flow.set(key, value);
}

function loadSeenAckKeys() {
  const saved = readContext(SEEN_ACKS_KEY);
  return Array.isArray(saved) ? saved.slice() : [];
}

function recordSeenAckKey(key) {
  const keys = loadSeenAckKeys();
  keys.push(key);
  while (keys.length > MAX_SEEN_ACKS) {
    keys.shift();
  }
  writeContext(SEEN_ACKS_KEY, keys);
}

function log(text) {
  s.logs.unshift({
    time: new Date(now).toLocaleTimeString("vi-VN"),
    message: text
  });
  s.logs = s.logs.slice(0, MAX_LOGS);
}

function isRetained(m) {
  return !!(m && (m.retain === true || m.retain === "true" || m.retain === 1));
}

function asText(v) {
  return typeof Buffer !== "undefined" && Buffer.isBuffer(v)
    ? v.toString("utf8")
    : String(v == null ? "" : v);
}

function asObject(v) {
  if (v && typeof v === "object" && !(typeof Buffer !== "undefined" && Buffer.isBuffer(v)) && !Array.isArray(v)) {
    return v;
  }
  if (typeof v !== "string" && !(typeof Buffer !== "undefined" && Buffer.isBuffer(v))) {
    return null;
  }
  try {
    const parsed = JSON.parse(asText(v));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch (e) {
    return null;
  }
}

function mapDoorState(v) {
  if (v === "closed") return "CLOSED";
  if (v === "open") return "OPEN";
  return null;
}

function mapActuatorState(v) {
  if (v === "locked") return "LOCKED";
  if (v === "unlocked") return "UNLOCKED";
  return null;
}

function isValidPendingObject(p) {
  return !!(
    p &&
    typeof p === "object" &&
    !Array.isArray(p) &&
    typeof p.request_id === "string" &&
    REQUEST_ID_RE.test(p.request_id) &&
    typeof p.session_id === "string" &&
    SESSION_ID_RE.test(p.session_id) &&
    typeof p.command === "string" &&
    VALID_COMMANDS.has(p.command) &&
    typeof p.source === "string" &&
    VALID_ACK_SOURCES.has(p.source) &&
    typeof p.sent_at === "number" &&
    Number.isFinite(p.sent_at)
  );
}

function clearPendingWithStatus(status, phase, reason, resultText, logText) {
  if (!s.pending) {
    return;
  }
  const prev = s.pending;
  s.pending = null;
  if (isValidPendingObject(prev)) {
    const cmdRecord = {
      request_id: prev.request_id,
      session_id: prev.session_id,
      command: prev.command,
      source: prev.source,
      sent_at: prev.sent_at,
      status: status,
      reason: reason,
      phase: phase,
      completed_at: now
    };
    if (typeof prev.scan_id === "string" && prev.scan_id.length > 0) {
      cmdRecord.scan_id = prev.scan_id;
    }
    s.lastCommand = cmdRecord;
  }
  if (resultText) {
    s.lastResult = resultText;
  }
  if (logText) {
    log(logText);
  }
}

function sanitizePending() {
  if (s.pending === null || s.pending === undefined) {
    s.pending = null;
    return;
  }
  if (!isValidPendingObject(s.pending)) {
    s.pending = null;
    log("Đã xóa trạng thái pending không hợp lệ");
    return;
  }
  if (!s.online || !s.brokerOnline || !s.telemetryReady || s.pending.session_id !== s.sessionId) {
    const cmd = s.pending.command;
    const src = s.pending.source;
    const reqId = s.pending.request_id;
    clearPendingWithStatus(
      "OFFLINE",
      "OFFLINE",
      "session_offline",
      "OFFLINE · Hủy chờ ACK " + cmd + " [" + src + "]",
      "Hủy chờ ACK " + cmd + " [" + src + "] (" + reqId + ") do thiết bị offline/đổi phiên"
    );
  }
}

function expirePending() {
  if (!s.pending) {
    return;
  }
  if (!isValidPendingObject(s.pending)) {
    s.pending = null;
    return;
  }
  const elapsed = now - s.pending.sent_at;
  const pastDeadline =
    typeof s.pending.expires_at === "number" &&
    Number.isFinite(s.pending.expires_at) &&
    now >= s.pending.expires_at;
  if (elapsed >= ACK_TIMEOUT_MS || pastDeadline) {
    const cmd = s.pending.command;
    const src = s.pending.source;
    const reqId = s.pending.request_id;
    clearPendingWithStatus(
      "TIMEOUT",
      "TIMEOUT",
      "ack_timeout",
      "TIMEOUT · " + cmd + " [" + src + "] · quá 8 giây không nhận ESP32 ACK",
      "TIMEOUT " + cmd + " [" + src + "] (" + reqId + ") quá 8 giây"
    );
  }
}

function enforceWatchdog() {
  if (!s.online && !s.telemetryReady) {
    return;
  }
  if (
    !Number.isFinite(s.lastHeartbeatTs) ||
    now - s.lastHeartbeatTs >= WATCHDOG_TIMEOUT_MS
  ) {
    s.online = false;
    s.telemetryReady = false;
    s.availability = "OFFLINE";
    s.lastHeartbeatTs = null;
    s.lastTelemetryTs = null;
    s.door = "UNKNOWN";
    s.actuatorTarget = "UNKNOWN";
    s.lockState = "UNKNOWN";
    if (s.pending) {
      const cmd = s.pending.command;
      const src = s.pending.source;
      const reqId = s.pending.request_id;
      clearPendingWithStatus(
        "OFFLINE",
        "OFFLINE",
        "telemetry_watchdog_timeout",
        "OFFLINE · Mất telemetry ESP32 quá 35 giây",
        "Hủy chờ ACK " + cmd + " [" + src + "] (" + reqId + ") do mất telemetry 35 giây"
      );
    } else {
      s.lastResult = "OFFLINE · Mất telemetry ESP32 quá 35 giây";
    }
    log("ESP32 OFFLINE (Watchdog: mất telemetry 35 giây)");
  }
}

// Run pending timeout & watchdog maintenance BEFORE processing late messages.
expirePending();
enforceWatchdog();
sanitizePending();

let ackAuditMsg = null;
const topic = msg && typeof msg.topic === "string" ? msg.topic : "";

if (topic === AVAILABILITY_TOPIC) {
  // Availability MAY be retained; sets broker reachability and session only.
  const data = asObject(msg.payload);
  if (
    data &&
    data.v === 1 &&
    data.device_id === REAL_DEVICE_ID &&
    typeof data.session_id === "string" &&
    SESSION_ID_RE.test(data.session_id) &&
    typeof data.online === "boolean"
  ) {
    if (data.online === false) {
      if (s.sessionId === null || data.session_id === s.sessionId) {
        const wasReachable = s.online || s.brokerOnline;
        if (s.pending) {
          const cmd = s.pending.command;
          const src = s.pending.source;
          const reqId = s.pending.request_id;
          clearPendingWithStatus(
            "OFFLINE",
            "OFFLINE",
            "device_offline",
            "OFFLINE · ESP32 ngắt kết nối MQTT",
            "Hủy chờ ACK " + cmd + " [" + src + "] (" + reqId + ") do ESP32 offline"
          );
        }
        s.brokerOnline = false;
        s.availability = "OFFLINE";
        s.online = false;
        s.telemetryReady = false;
        s.sessionId = null;
        s.lastHeartbeatTs = null;
        s.lastTelemetryTs = null;
        s.lastTelemetryUptimeMs = null;
        s.lastTelemetrySource = null;
        s.door = "UNKNOWN";
        s.actuatorTarget = "UNKNOWN";
        s.lockState = "UNKNOWN";
        if (wasReachable) {
          s.lastResult = "OFFLINE · ESP32 mất kết nối MQTT (LWT)";
          log("ESP32 mất kết nối MQTT (availability offline)");
        }
      }
    } else {
      // data.online === true
      const isNewSession = s.sessionId !== data.session_id;
      if (isNewSession) {
        if (s.pending) {
          const cmd = s.pending.command;
          const src = s.pending.source;
          const reqId = s.pending.request_id;
          clearPendingWithStatus(
            "OFFLINE",
            "OFFLINE",
            "session_changed",
            "Phiên ESP32 mới · Đang chờ telemetry mới",
            "Hủy chờ ACK " + cmd + " [" + src + "] (" + reqId + ") do ESP32 tạo phiên mới"
          );
        }
        s.sessionId = data.session_id;
        s.brokerOnline = true;
        s.availability = "ONLINE";
        // Retained/fresh availability alone NEVER authorizes commands.
        s.online = false;
        s.telemetryReady = false;
        s.lastHeartbeatTs = null;
        s.lastTelemetryTs = null;
        s.lastTelemetryUptimeMs = null;
        s.lastTelemetrySource = null;
        s.door = "UNKNOWN";
        s.actuatorTarget = "UNKNOWN";
        s.lockState = "UNKNOWN";
        s.lastResult = "Broker ONLINE (phiên " + data.session_id.slice(0, 8) + "…) · Chờ telemetry mới";
        log("ESP32 kết nối broker (phiên " + data.session_id.slice(0, 8) + "…), đang chờ telemetry mới");
      } else if (!s.brokerOnline) {
        s.brokerOnline = true;
        s.availability = "ONLINE";
        // Still requires fresh monotonic telemetry to set s.online = true.
      }
    }
  }
} else if (topic === TELEMETRY_TOPIC) {
  // Telemetry MUST be unretained, valid v1, same online session, strictly monotonic safe integer uptime_ms.
  if (!isRetained(msg)) {
    const data = asObject(msg.payload);
    const mappedDoor = data ? mapDoorState(data.door_state) : null;
    const mappedLock = data ? mapActuatorState(data.lock_state) : null;
    const mappedActuator = data ? mapActuatorState(data.actuator_target) : null;
    const validUptimeSec =
      data &&
      (data.uptime_sec === undefined ||
        (typeof data.uptime_sec === "number" &&
          Number.isSafeInteger(data.uptime_sec) &&
          data.uptime_sec >= 0));
    if (
      data &&
      data.v === 1 &&
      data.device_id === REAL_DEVICE_ID &&
      typeof data.session_id === "string" &&
      SESSION_ID_RE.test(data.session_id) &&
      s.brokerOnline === true &&
      s.sessionId === data.session_id &&
      typeof data.uptime_ms === "number" &&
      Number.isSafeInteger(data.uptime_ms) &&
      data.uptime_ms >= 0 &&
      validUptimeSec &&
      (s.lastTelemetryUptimeMs === null || data.uptime_ms > s.lastTelemetryUptimeMs) &&
      mappedDoor !== null &&
      mappedLock !== null &&
      mappedActuator !== null &&
      typeof data.source === "string" &&
      VALID_TELEMETRY_SOURCES.has(data.source)
    ) {
      const wasOnline = s.online;
      const prevDoor = s.door;
      s.lastHeartbeatTs = now;
      s.lastTelemetryTs = now;
      s.lastTelemetryUptimeMs = data.uptime_ms;
      s.lastTelemetrySource = data.source;
      s.availability = "ONLINE";
      s.telemetryReady = true;
      s.online = true;
      s.door = mappedDoor;
      s.actuatorTarget = mappedActuator;
      s.lockState = mappedLock;
      s.servoMeasured = "NOT_MEASURED";
      s.bolt = "UNKNOWN";
      if (!wasOnline) {
        log("ESP32 ONLINE (đã nhận telemetry phiên " + data.session_id.slice(0, 8) + "…)");
      }
      if (prevDoor !== mappedDoor) {
        log("Cửa (Reed): " + (mappedDoor === "OPEN" ? "ĐANG MỞ (OPEN)" : "ĐÃ ĐÓNG (CLOSED)"));
      }
      // Never infer command execution or clear pending from telemetry.
    }
  }
} else if (topic === ACK_TOPIC) {
  // ACK MUST be unretained, valid v1, correlated within 8s to active pending on session_id + request_id + command + source.
  if (!isRetained(msg)) {
    const ack = asObject(msg.payload);
    const mappedDoor = ack ? mapDoorState(ack.door_state) : null;
    const mappedLock = ack ? mapActuatorState(ack.lock_state) : null;
    const mappedActuator = ack ? mapActuatorState(ack.actuator_target) : null;
    const reason =
      ack && typeof ack.reason === "string" ? ack.reason.trim() : "";
    if (
      ack &&
      ack.v === 1 &&
      ack.device_id === REAL_DEVICE_ID &&
      typeof ack.session_id === "string" &&
      SESSION_ID_RE.test(ack.session_id) &&
      typeof ack.request_id === "string" &&
      REQUEST_ID_RE.test(ack.request_id) &&
      typeof ack.command === "string" &&
      VALID_COMMANDS.has(ack.command) &&
      typeof ack.source === "string" &&
      VALID_ACK_SOURCES.has(ack.source) &&
      typeof ack.status === "string" &&
      VALID_ACK_STATUSES.has(ack.status) &&
      reason.length > 0 &&
      reason.length <= 64 &&
      typeof ack.uptime_ms === "number" &&
      Number.isSafeInteger(ack.uptime_ms) &&
      ack.uptime_ms >= 0 &&
      mappedDoor !== null &&
      mappedLock !== null &&
      mappedActuator !== null
    ) {
      const pending = s.pending;
      const seenKeys = loadSeenAckKeys();
      const ackKey = ack.session_id + ":" + ack.request_id;
      const isCorrelated = !!(
        s.online === true &&
        s.brokerOnline === true &&
        s.telemetryReady === true &&
        s.sessionId === ack.session_id &&
        isValidPendingObject(pending) &&
        pending.session_id === ack.session_id &&
        pending.request_id === ack.request_id &&
        pending.command === ack.command &&
        pending.source === ack.source &&
        seenKeys.indexOf(ackKey) === -1
      );
      if (isCorrelated) {
        const elapsed = now - pending.sent_at;
        const beforeDeadline =
          typeof pending.expires_at !== "number" ||
          !Number.isFinite(pending.expires_at) ||
          now < pending.expires_at;
        if (elapsed >= 0 && elapsed < ACK_TIMEOUT_MS && beforeDeadline) {
          recordSeenAckKey(ackKey);
          s.pending = null;
          // Do not let stale ACK overwrite newer physical/telemetry observations.
          if (s.lastTelemetryUptimeMs === null || ack.uptime_ms >= s.lastTelemetryUptimeMs) {
            const prevDoor = s.door;
            s.door = mappedDoor;
            s.actuatorTarget = mappedActuator;
            s.lockState = mappedLock;
            if (prevDoor !== mappedDoor) {
              log("Cửa (Reed): " + (mappedDoor === "OPEN" ? "ĐANG MỞ (OPEN)" : "ĐÃ ĐÓNG (CLOSED)"));
            }
          }
          const phase = ack.status === "EXECUTED" ? "ACK_EXECUTED" : "ACK_REJECTED";
          const ackRecord = {
            request_id: ack.request_id,
            session_id: ack.session_id,
            command: ack.command,
            source: ack.source,
            status: ack.status,
            reason: reason,
            phase: phase,
            uptime_ms: ack.uptime_ms,
            door_state: ack.door_state,
            lock_state: ack.lock_state,
            actuator_target: ack.actuator_target,
            roundtrip_ms: elapsed,
            received_at: now
          };
          if (typeof pending.scan_id === "string" && pending.scan_id.length > 0) {
            ackRecord.scan_id = pending.scan_id;
          }
          s.lastAck = ackRecord;

          const cmdRecord = {
            request_id: pending.request_id,
            session_id: pending.session_id,
            command: pending.command,
            source: pending.source,
            sent_at: pending.sent_at,
            status: ack.status,
            reason: reason,
            phase: phase,
            roundtrip_ms: elapsed,
            completed_at: now
          };
          if (typeof pending.scan_id === "string" && pending.scan_id.length > 0) {
            cmdRecord.scan_id = pending.scan_id;
          }
          s.lastCommand = cmdRecord;
          s.lastRoundtrip = elapsed;

          if (ack.status === "EXECUTED") {
            s.lastResult =
              "ESP32 ACK EXECUTED · " +
              ack.command +
              " [" +
              ack.source +
              "] · " +
              elapsed +
              " ms";
            log(
              "ESP32 ACK EXECUTED: " +
                ack.command +
                " [" +
                ack.source +
                "] (" +
                ack.request_id +
                ", " +
                elapsed +
                " ms)"
            );
          } else {
            s.lastResult =
              "ESP32 ACK REJECTED · " +
              ack.command +
              " [" +
              ack.source +
              "] (" +
              reason +
              ") · " +
              elapsed +
              " ms";
            log(
              "ESP32 ACK REJECTED: " +
                ack.command +
                " [" +
                ack.source +
                "] (" +
                reason +
                ", " +
                ack.request_id +
                ")"
            );
          }

          ackAuditMsg = {
            topic: EVENTS_TOPIC,
            retain: false,
            payload: {
              v: 1,
              device_id: REAL_DEVICE_ID,
              session_id: ack.session_id,
              event_id: ack.session_id + "-ack-" + ack.request_id,
              event: ack.status === "EXECUTED" ? "command_executed" : "command_rejected",
              source: ack.source,
              request_id: ack.request_id,
              command: ack.command,
              detail: ack.command + " " + ack.status.toLowerCase() + " (" + reason + ")",
              door_state: ack.door_state,
              lock_state: ack.lock_state,
              event_uptime_sec: Math.floor(ack.uptime_ms / 1000),
              buffered: false
            }
          };
        }
      }
    }
  }
} else if (topic === TICK_TOPIC) {
  // Handled by maintenance checks before and after branch.
}

// Re-run timeout, watchdog, and single-pending checks on every tick/invocation.
expirePending();
enforceWatchdog();
sanitizePending();

s.updatedAt = new Date(now).toISOString();
flow.set("sl23_dashboard_state", s);
return [{ payload: { kind: "snapshot", state: s } }, ackAuditMsg];
