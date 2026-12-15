const REAL_COMMAND_TOPIC = "smartlock/hoc_duong/esp32_door_01/command";
const ACTIVE_SCAN_KEY = "sl23_active_face_scan";
const RFID_DEDUP_KEY = "sl23_rfid_accepted_events";

const WATCHDOG_TIMEOUT_MS = 35000;
const ACK_TIMEOUT_MS = 8000;
const COMMAND_TTL_MS = 8000;
const COMMAND_COOLDOWN_MS = 750;
const RFID_MAX_AGE_MS = 8000;
const RFID_MAX_FUTURE_MS = 1000;
const MAX_LOGS = 30;
const MAX_RFID_DEDUP = 128;

const SESSION_ID_RE = /^[0-9a-f]{32}$/;
const HEX_ID_RE = /^[0-9a-f]{24,32}$/;
const VALID_COMMANDS = new Set(["LOCK", "UNLOCK", "DENY"]);
const VALID_ORIGINS = new Set(["web", "rfid", "face"]);

const now = typeof Date.now === "function" ? Date.now() : new Date().getTime();

function readEnv(key) {
  if (typeof env !== "undefined" && env !== null) {
    if (typeof env.get === "function") {
      return env.get(key);
    }
    if (Object.prototype.hasOwnProperty.call(env, key)) {
      return env[key];
    }
  }
  return undefined;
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

function warn(text) {
  if (typeof node !== "undefined" && node && typeof node.warn === "function") {
    node.warn(text);
  }
}

function generateRequestId(prevId) {
  for (let attempt = 0; attempt < 4; attempt += 1) {
    let id = "";
    try {
      const gCrypto =
        (typeof crypto !== "undefined" && crypto) ||
        (typeof globalThis !== "undefined" && globalThis && globalThis.crypto) ||
        null;
      if (gCrypto && typeof gCrypto.randomBytes === "function") {
        id = gCrypto.randomBytes(16).toString("hex");
      } else if (gCrypto && typeof gCrypto.getRandomValues === "function") {
        const bytes = new Uint8Array(16);
        gCrypto.getRandomValues(bytes);
        for (let i = 0; i < bytes.length; i += 1) {
          id += bytes[i].toString(16).padStart(2, "0");
        }
      }
    } catch (e) {
      id = "";
    }
    if (!HEX_ID_RE.test(id)) {
      const hex = "0123456789abcdef";
      id = "";
      for (let i = 0; i < 32; i += 1) {
        id += hex.charAt(Math.floor(Math.random() * 16));
      }
    }
    if (id !== prevId) {
      return id;
    }
  }
  const hex = "0123456789abcdef";
  let fallback = "";
  for (let i = 0; i < 32; i += 1) {
    fallback += hex.charAt(Math.floor(Math.random() * 16));
  }
  return fallback;
}

let s = flow.get("sl23_dashboard_state");
if (!s || typeof s !== "object" || Array.isArray(s)) {
  warn("Chưa khởi tạo trạng thái Dashboard");
  return null;
}
s.protocolVersion = 1;
s.deviceId = "esp32_door_01";
s.deviceMode = "real";
if (!Array.isArray(s.logs)) {
  s.logs = [];
}

const body = msg && msg.payload;
if (
  !body ||
  typeof body !== "object" ||
  Array.isArray(body) ||
  body.action !== "command" ||
  typeof body.command !== "string" ||
  !VALID_COMMANDS.has(body.command)
) {
  return null;
}

const command = body.command;
const origin = typeof msg.smartlockOrigin === "string" ? msg.smartlockOrigin : "";

function log(text) {
  s.logs.unshift({
    time: new Date(now).toLocaleTimeString("vi-VN"),
    message: text
  });
  s.logs = s.logs.slice(0, MAX_LOGS);
}

function reject(code, reason, extra) {
  const rec = {
    request_id: null,
    session_id: typeof s.sessionId === "string" ? s.sessionId : null,
    command: command,
    source: VALID_ORIGINS.has(origin) ? origin : "unknown",
    sent_at: now,
    status: "REJECTED",
    reason: code,
    phase: "GATE_REJECTED",
    detail: reason
  };
  if (extra && typeof extra === "object" && typeof extra.scan_id === "string" && extra.scan_id.length > 0) {
    rec.scan_id = extra.scan_id;
  }
  s.lastCommand = rec;
  s.lastResult = reason;
  s.updatedAt = new Date(now).toISOString();
  log(reason);
  flow.set("sl23_dashboard_state", s);
  return [null, { payload: { kind: "snapshot", state: s } }];
}

if (!VALID_ORIGINS.has(origin)) {
  return reject("unknown_source", "Từ chối lệnh: thiếu hoặc sai nguồn smartlockOrigin");
}

// 1. Source-command authorization matrix
if (origin === "web" && command !== "LOCK" && command !== "UNLOCK") {
  return reject("unauthorized_source", "Web chỉ được gửi lệnh LOCK hoặc UNLOCK");
}
if (origin === "rfid" && command !== "UNLOCK" && command !== "DENY") {
  return reject("unauthorized_source", "RFID chỉ được gửi lệnh UNLOCK hoặc DENY");
}
if (origin === "face" && command !== "UNLOCK") {
  return reject("unauthorized_source", "Face AI chỉ được phép gửi lệnh UNLOCK");
}

// 2. Face on-demand scan authorization (SMARTLOCK_FACE_AUTO_UNLOCK explicit true; SMARTLOCK_FACE_REQUIRE_SCAN always active)
let activeFaceScan = null;
let verifiedFaceScanId = null;
if (origin === "face") {
  const autoUnlock = readEnv("SMARTLOCK_FACE_AUTO_UNLOCK");
  if (autoUnlock !== true && autoUnlock !== "true") {
    return reject(
      "face_auto_unlock_disabled",
      "Face AI bị từ chối: SMARTLOCK_FACE_AUTO_UNLOCK chưa bật"
    );
  }
  const bodyScanId = typeof body.scan_id === "string" ? body.scan_id : null;
  const msgScanId = typeof msg.scan_id === "string" ? msg.scan_id : null;
  if (bodyScanId && msgScanId && bodyScanId !== msgScanId) {
    return reject("face_scan_mismatch", "Face AI bị từ chối: scan_id không nhất quán");
  }
  const incomingScanId = bodyScanId || msgScanId;
  if (!incomingScanId || !HEX_ID_RE.test(incomingScanId)) {
    return reject("face_scan_required", "Face AI bị từ chối: thiếu scan_id hợp lệ");
  }
  const candidate = flow.get(ACTIVE_SCAN_KEY);
  if (
    !candidate ||
    typeof candidate !== "object" ||
    Array.isArray(candidate) ||
    typeof candidate.scanId !== "string" ||
    !HEX_ID_RE.test(candidate.scanId) ||
    candidate.scanId !== incomingScanId
  ) {
    return reject("face_scan_inactive", "Face AI bị từ chối: không khớp phiên quét đang hoạt động");
  }
  if (candidate.cancelled === true || candidate.ended === true) {
    return reject(
      "face_scan_ended",
      "Face AI bị từ chối: phiên quét gương mặt đã hủy hoặc kết thúc",
      { scan_id: incomingScanId }
    );
  }
  if (
    typeof candidate.expiresAt !== "number" ||
    !Number.isFinite(candidate.expiresAt) ||
    now >= candidate.expiresAt
  ) {
    return reject(
      "face_scan_expired",
      "Face AI bị từ chối: phiên quét gương mặt đã hết hạn",
      { scan_id: incomingScanId }
    );
  }
  if (
    typeof candidate.intentAt !== "number" ||
    !Number.isFinite(candidate.intentAt) ||
    candidate.intentAt > now + 1000
  ) {
    return reject(
      "face_intent_missing",
      "Face AI bị từ chối: chưa có xác nhận nhận diện hợp lệ cho phiên quét",
      { scan_id: incomingScanId }
    );
  }
  if (candidate.dispatchedRequestId) {
    return reject(
      "face_scan_already_dispatched",
      "Face AI bị từ chối: phiên quét này đã gửi yêu cầu mở khóa trước đó",
      { scan_id: incomingScanId }
    );
  }
  activeFaceScan = candidate;
  verifiedFaceScanId = incomingScanId;
}

const rejectExtra = verifiedFaceScanId ? { scan_id: verifiedFaceScanId } : null;

// 3. Verify fresh online monotonic telemetry readiness (35s watchdog)
const hasHeartbeatTs = typeof s.lastHeartbeatTs === "number" && Number.isFinite(s.lastHeartbeatTs);
const serverElapsed = hasHeartbeatTs ? Math.max(0, Math.trunc(now - s.lastHeartbeatTs)) : Infinity;
const isTelemetryFresh = !!(
  s.online === true &&
  s.brokerOnline === true &&
  s.telemetryReady === true &&
  typeof s.sessionId === "string" &&
  SESSION_ID_RE.test(s.sessionId) &&
  hasHeartbeatTs &&
  serverElapsed < WATCHDOG_TIMEOUT_MS &&
  typeof s.lastTelemetryUptimeMs === "number" &&
  Number.isSafeInteger(s.lastTelemetryUptimeMs) &&
  s.lastTelemetryUptimeMs >= 0
);

if (!isTelemetryFresh) {
  if (s.online && hasHeartbeatTs && serverElapsed >= WATCHDOG_TIMEOUT_MS) {
    s.online = false;
    s.telemetryReady = false;
    s.availability = "OFFLINE";
    s.lastHeartbeatTs = null;
    s.lastTelemetryTs = null;
    s.door = "UNKNOWN";
    s.actuatorTarget = "UNKNOWN";
    s.lockState = "UNKNOWN";
    s.pending = null;
  }
  return reject(
    "device_offline",
    "Không gửi lệnh " + command + " [" + origin + "]: ESP32 chưa ONLINE hoặc chưa có telemetry mới",
    rejectExtra
  );
}

// 4. Estimate current device uptime safely (never negative, safe integers, exact 8000 ms TTL)
const estimatedNowUptimeMs = s.lastTelemetryUptimeMs + serverElapsed;
const expiresUptimeMs = estimatedNowUptimeMs + COMMAND_TTL_MS;
if (
  !Number.isSafeInteger(estimatedNowUptimeMs) ||
  estimatedNowUptimeMs < 0 ||
  !Number.isSafeInteger(expiresUptimeMs) ||
  expiresUptimeMs - estimatedNowUptimeMs !== COMMAND_TTL_MS
) {
  return reject("invalid_uptime", "Không gửi lệnh: ước lượng uptime thiết bị không hợp lệ", rejectExtra);
}

// 5. RFID metadata verification (session, freshness, bounded dedup check before acceptance)
let rfidEventId = null;
let rfidAcceptedEvents = null;
if (origin === "rfid") {
  const rfid = msg.rfid;
  if (!rfid || typeof rfid !== "object" || Array.isArray(rfid)) {
    return reject("rfid_missing_metadata", "RFID bị từ chối: thiếu ngữ cảnh xác thực msg.rfid");
  }
  const rawEventId = typeof rfid.eventId === "string" ? rfid.eventId.trim() : "";
  if (rawEventId.length === 0 || rawEventId.length > 128) {
    return reject("rfid_invalid_event_id", "RFID bị từ chối: eventId không hợp lệ");
  }
  if (typeof rfid.sessionId !== "string" || !SESSION_ID_RE.test(rfid.sessionId)) {
    return reject("rfid_invalid_session", "RFID bị từ chối: sessionId không hợp lệ");
  }
  if (rfid.sessionId !== s.sessionId) {
    return reject("rfid_session_mismatch", "RFID bị từ chối: sessionId không khớp phiên ESP32 hiện tại");
  }
  if (
    typeof rfid.scanUptimeMs !== "number" ||
    !Number.isSafeInteger(rfid.scanUptimeMs) ||
    rfid.scanUptimeMs < 0
  ) {
    return reject("rfid_invalid_uptime", "RFID bị từ chối: scanUptimeMs không hợp lệ");
  }
  const scanAgeMs = estimatedNowUptimeMs - rfid.scanUptimeMs;
  if (scanAgeMs > RFID_MAX_AGE_MS) {
    return reject("rfid_stale", "RFID bị từ chối: lượt quét thẻ đã quá hạn 8 giây");
  }
  if (scanAgeMs < -RFID_MAX_FUTURE_MS) {
    return reject("rfid_future", "RFID bị từ chối: scanUptimeMs vượt quá 1 giây trong tương lai");
  }
  const savedEvents = readContext(RFID_DEDUP_KEY);
  rfidAcceptedEvents = Array.isArray(savedEvents) ? savedEvents.slice() : [];
  if (rfidAcceptedEvents.indexOf(rawEventId) !== -1) {
    return reject("rfid_duplicate_event", "RFID bị từ chối: lượt quét thẻ đã được xử lý trước đó");
  }
  rfidEventId = rawEventId;
}

// 6. Expire stale pending if tick has not run yet, then block overlapping pending commands
if (s.pending) {
  const pendingValid =
    typeof s.pending === "object" &&
    !Array.isArray(s.pending) &&
    typeof s.pending.sent_at === "number" &&
    Number.isFinite(s.pending.sent_at);
  const pendingExpired =
    !pendingValid ||
    s.pending.session_id !== s.sessionId ||
    now - s.pending.sent_at >= ACK_TIMEOUT_MS ||
    (typeof s.pending.expires_at === "number" &&
      Number.isFinite(s.pending.expires_at) &&
      now >= s.pending.expires_at);
  if (pendingExpired) {
    s.pending = null;
  } else {
    return reject(
      "command_pending",
      "Đang chờ ESP32 ACK lệnh trước (" + s.pending.command + "), không gửi lệnh chồng",
      rejectExtra
    );
  }
}

// 7. Cooldown >= 750 ms from last accepted command
if (
  typeof s.lastAcceptedCommandAt === "number" &&
  Number.isFinite(s.lastAcceptedCommandAt) &&
  now - s.lastAcceptedCommandAt < COMMAND_COOLDOWN_MS
) {
  return reject(
    "cooldown",
    "Từ chối lệnh " + command + " [" + origin + "]: chưa đủ 750 ms từ lệnh hợp lệ trước",
    rejectExtra
  );
}

// 8. Physical Reed CLOSED interlock for any servo movement (LOCK and UNLOCK); DENY bypasses Reed check
if ((command === "LOCK" || command === "UNLOCK") && s.door !== "CLOSED") {
  return reject(
    "door_not_closed",
    "Không " + command + " [" + origin + "]: Reed chưa xác nhận cửa CLOSED",
    rejectExtra
  );
}

// 9. All checks passed -> create canonical v1 non-retained command
const prevRequestId =
  s.lastCommand && typeof s.lastCommand.request_id === "string"
    ? s.lastCommand.request_id
    : null;
const requestId = generateRequestId(prevRequestId);

const canonicalRequest = {
  v: 1,
  command: command,
  request_id: requestId,
  source: origin,
  session_id: s.sessionId,
  issued_uptime_ms: estimatedNowUptimeMs,
  expires_uptime_ms: expiresUptimeMs
};

// Bounded RFID deduplication recorded strictly AFTER acceptance
if (origin === "rfid" && rfidEventId && rfidAcceptedEvents) {
  rfidAcceptedEvents.push(rfidEventId);
  while (rfidAcceptedEvents.length > MAX_RFID_DEDUP) {
    rfidAcceptedEvents.shift();
  }
  writeContext(RFID_DEDUP_KEY, rfidAcceptedEvents);
}

// Bind dispatched request_id to active Face scan intent
if (origin === "face" && activeFaceScan && verifiedFaceScanId) {
  activeFaceScan.dispatchedRequestId = requestId;
  activeFaceScan.dispatchedAt = now;
  flow.set(ACTIVE_SCAN_KEY, activeFaceScan);
}

const pendingRecord = {
  request_id: requestId,
  session_id: s.sessionId,
  command: command,
  source: origin,
  sent_at: now,
  expires_at: now + ACK_TIMEOUT_MS,
  issued_uptime_ms: estimatedNowUptimeMs,
  expires_uptime_ms: expiresUptimeMs
};
if (verifiedFaceScanId) {
  pendingRecord.scan_id = verifiedFaceScanId;
}

const lastCommandRecord = {
  request_id: requestId,
  session_id: s.sessionId,
  command: command,
  source: origin,
  sent_at: now,
  status: "PENDING",
  phase: "PENDING"
};
if (verifiedFaceScanId) {
  lastCommandRecord.scan_id = verifiedFaceScanId;
}

s.pending = pendingRecord;
s.lastCommand = lastCommandRecord;
s.lastAcceptedCommandAt = now;
s.lastResult = "Đang chờ ESP32 ACK: " + command + " [" + origin + "]";
s.updatedAt = new Date(now).toISOString();
log("Gửi lệnh " + command + " [" + origin + "] (" + requestId + ")");
flow.set("sl23_dashboard_state", s);

const outgoing = {
  topic: REAL_COMMAND_TOPIC,
  qos: 0,
  retain: false,
  payload: JSON.stringify(canonicalRequest)
};

return [outgoing, { payload: { kind: "snapshot", state: s } }];
