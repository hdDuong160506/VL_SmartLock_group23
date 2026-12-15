const ACTIVE_SCAN_KEY = "sl23_active_face_scan";
const DASHBOARD_STATE_KEY = "sl23_dashboard_state";
const UNLOCK_WAIT_KEY = "sl23_face_unlock_wait";

const UI_REQUEST_TOPIC = "__face_scan_ui";
const TICK_TOPIC = "__tick";
const SCAN_REQUEST_TOPIC = "smartlock/group23/private/face_scan/request";
const SCAN_STATUS_TOPIC = "smartlock/group23/private/face_scan/status";

const DEFAULT_CAMERA_ID = "ov3660";
const SCAN_DURATION_MS = 12000;
const UNLOCK_ACK_TIMEOUT_MS = 8000;
const RECOGNIZED_GRACE_MS = 1500;
const STATUS_MAX_AGE_MS = 15000;
const STATUS_MAX_FUTURE_MS = 2000;
const MAX_STATUS_BYTES = 4096;

const SCAN_ID_RE = /^[0-9a-f]{24,32}$/;
const REQUEST_ID_RE = /^[0-9a-f]{24,32}$/;
const SESSION_ID_RE = /^[0-9a-f]{32}$/;
const CAMERA_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;
const PERSON_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const ISO_UTC_RE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(?:Z|\+00:00)$/;
const VALID_W12_STATUSES = new Set([
    "STARTED",
    "RECOGNIZED",
    "TIMEOUT",
    "CAMERA_ERROR",
    "CANCELLED",
    "MODEL_ERROR"
]);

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

function readFlow(key) {
    if (typeof flow !== "undefined" && flow !== null && typeof flow.get === "function") {
        return flow.get(key);
    }
    return undefined;
}

function writeFlow(key, value) {
    if (typeof flow !== "undefined" && flow !== null && typeof flow.set === "function") {
        flow.set(key, value);
    }
}

function readContext(key) {
    if (typeof context !== "undefined" && context !== null && typeof context.get === "function") {
        return context.get(key);
    }
    return readFlow(key);
}

function writeContext(key, value) {
    if (typeof context !== "undefined" && context !== null && typeof context.set === "function") {
        context.set(key, value);
        return;
    }
    writeFlow(key, value);
}

function isAutoUnlockEnabled() {
    const raw = readEnv("SMARTLOCK_FACE_AUTO_UNLOCK");
    return raw === true || raw === "true";
}

function getExpectedCameraId() {
    const raw = readEnv("SMARTLOCK_FACE_CAMERA_ID");
    if (typeof raw === "string") {
        const trimmed = raw.trim();
        if (trimmed && CAMERA_ID_RE.test(trimmed)) {
            return trimmed;
        }
    }
    return DEFAULT_CAMERA_ID;
}

function generateScanId() {
    try {
        const gCrypto =
            (typeof crypto !== "undefined" && crypto) ||
            (typeof globalThis !== "undefined" && globalThis && globalThis.crypto) ||
            null;
        if (gCrypto && typeof gCrypto.randomBytes === "function") {
            return gCrypto.randomBytes(16).toString("hex");
        }
        if (gCrypto && typeof gCrypto.getRandomValues === "function") {
            const bytes = new Uint8Array(16);
            gCrypto.getRandomValues(bytes);
            let out = "";
            for (let i = 0; i < bytes.length; i += 1) {
                out += bytes[i].toString(16).padStart(2, "0");
            }
            return out;
        }
    } catch (e) {
        // fall through to Math.random hex generator in minimal sandboxes
    }
    const hex = "0123456789abcdef";
    let out = "";
    for (let i = 0; i < 32; i += 1) {
        out += hex.charAt(Math.floor(Math.random() * 16));
    }
    return out;
}

function getClientSocketId(m) {
    if (
        m &&
        m._client &&
        typeof m._client === "object" &&
        typeof m._client.socketId === "string"
    ) {
        const sid = m._client.socketId.trim();
        if (sid.length > 0 && sid.length <= 128) {
            return sid;
        }
    }
    return null;
}

function parseIsoUtcMs(value) {
    if (typeof value !== "string") {
        return NaN;
    }
    const match = ISO_UTC_RE.exec(value);
    if (!match) {
        return NaN;
    }
    const parsed = Date.parse(value);
    if (!Number.isFinite(parsed)) {
        return NaN;
    }
    const dt = new Date(parsed);
    if (
        dt.getUTCFullYear() !== Number(match[1]) ||
        dt.getUTCMonth() + 1 !== Number(match[2]) ||
        dt.getUTCDate() !== Number(match[3]) ||
        dt.getUTCHours() !== Number(match[4]) ||
        dt.getUTCMinutes() !== Number(match[5]) ||
        dt.getUTCSeconds() !== Number(match[6])
    ) {
        return NaN;
    }
    return parsed;
}

function parseJsonObject(raw) {
    if (raw === null || raw === undefined) {
        return null;
    }
    let obj = null;
    if (typeof Buffer !== "undefined" && Buffer.isBuffer(raw)) {
        if (raw.length === 0 || raw.length > MAX_STATUS_BYTES) {
            return null;
        }
        try {
            obj = JSON.parse(raw.toString("utf8"));
        } catch (e) {
            return null;
        }
    } else if (typeof Uint8Array !== "undefined" && raw instanceof Uint8Array) {
        if (raw.byteLength === 0 || raw.byteLength > MAX_STATUS_BYTES) {
            return null;
        }
        try {
            const text =
                typeof TextDecoder !== "undefined"
                    ? new TextDecoder("utf-8").decode(raw)
                    : String.fromCharCode.apply(null, Array.prototype.slice.call(raw));
            obj = JSON.parse(text);
        } catch (e) {
            return null;
        }
    } else if (typeof raw === "string") {
        if (raw.length === 0 || raw.length > MAX_STATUS_BYTES) {
            return null;
        }
        try {
            obj = JSON.parse(raw);
        } catch (e) {
            return null;
        }
    } else if (typeof raw === "object" && !Array.isArray(raw)) {
        obj = raw;
    } else {
        return null;
    }
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
        return null;
    }
    return obj;
}

const now = typeof Date.now === "function" ? Date.now() : new Date().getTime();
const autoUnlock = isAutoUnlockEnabled();
const expectedCameraId = getExpectedCameraId();

function makeUiMessage(socketId, status, extra) {
    const data = extra && typeof extra === "object" ? extra : {};
    const payload = {
        kind: "face-scan-ui",
        status: status,
        scan_id: data.scan_id !== undefined ? data.scan_id : null,
        active: data.active === true,
        phase: data.phase || status,
        message: data.message || "",
        person_id: data.person_id !== undefined ? data.person_id : null,
        auto_unlock: data.auto_unlock !== undefined ? data.auto_unlock === true : autoUnlock,
        expires_at: data.expires_at !== undefined ? data.expires_at : null,
        updated_at: new Date(now).toISOString()
    };
    if (data.detail) {
        payload.detail = data.detail;
    }
    return {
        topic: UI_REQUEST_TOPIC,
        _client: { socketId: socketId },
        payload: payload
    };
}

function makeMqttCommand(cmdType, scanId, cameraId, expiresAt) {
    return {
        topic: SCAN_REQUEST_TOPIC,
        qos: 0,
        retain: false,
        payload: JSON.stringify({
            type: cmdType,
            scan_id: scanId,
            camera_id: cameraId,
            expires_at: expiresAt
        })
    };
}

function loadActiveScan() {
    const active = readFlow(ACTIVE_SCAN_KEY);
    if (
        !active ||
        typeof active !== "object" ||
        Array.isArray(active) ||
        typeof active.scanId !== "string" ||
        !SCAN_ID_RE.test(active.scanId) ||
        typeof active.clientId !== "string" ||
        !active.clientId ||
        typeof active.expiresAt !== "number" ||
        !Number.isFinite(active.expiresAt)
    ) {
        return null;
    }
    return active;
}

function loadUnlockWait() {
    const wait = readContext(UNLOCK_WAIT_KEY);
    if (
        !wait ||
        typeof wait !== "object" ||
        Array.isArray(wait) ||
        typeof wait.scanId !== "string" ||
        typeof wait.clientId !== "string" ||
        !wait.clientId ||
        typeof wait.intentAt !== "number" ||
        !Number.isFinite(wait.intentAt) ||
        typeof wait.deadlineAt !== "number" ||
        !Number.isFinite(wait.deadlineAt)
    ) {
        return null;
    }
    return wait;
}

function statusMessageForActive(status, personId) {
    if (status === "STARTED") {
        return "Đang quét gương mặt trên camera...";
    }
    if (status === "RECOGNIZED") {
        return personId
            ? "Đã nhận diện gương mặt (" + personId + ") · Đang kiểm tra điều kiện mở khóa..."
            : "Đã nhận diện gương mặt · Đang kiểm tra điều kiện mở khóa...";
    }
    return "Đã gửi yêu cầu nhận diện gương mặt...";
}

function statusMessageForTerminal(status, personId) {
    if (status === "TIMEOUT") {
        return "Hết thời gian nhận diện (12 giây), chưa khớp gương mặt hợp lệ.";
    }
    if (status === "CAMERA_ERROR") {
        return "Lỗi kết nối hoặc đọc khung hình từ camera ESP32-CAM.";
    }
    if (status === "CANCELLED") {
        return "Phiên nhận diện gương mặt đã bị hủy.";
    }
    if (status === "MODEL_ERROR") {
        return "Lỗi mô hình nhận diện cục bộ (chưa huấn luyện hoặc bị thay đổi).";
    }
    if (status === "RECOGNIZED") {
        const who = personId ? " (" + personId + ")" : "";
        return "Đã nhận diện gương mặt hợp lệ" + who + " (mở khóa tự động đang tắt).";
    }
    return "Phiên nhận diện đã kết thúc.";
}

function promoteActiveIntentIfReady(active) {
    if (!active || active.intentAt === undefined || active.intentAt === null) {
        return null;
    }
    if (typeof active.intentAt !== "number" || !Number.isFinite(active.intentAt)) {
        return null;
    }
    writeFlow(ACTIVE_SCAN_KEY, null);
    const dispatchedReqId =
        typeof active.dispatchedRequestId === "string" &&
        REQUEST_ID_RE.test(active.dispatchedRequestId)
            ? active.dispatchedRequestId
            : null;
    const wait = {
        scanId: active.scanId,
        clientId: active.clientId,
        personId: active.intentPersonId || active.recognizedPersonId || null,
        intentAt: active.intentAt,
        deadlineAt: active.intentAt + UNLOCK_ACK_TIMEOUT_MS,
        commandObserved: false,
        requestId: dispatchedReqId,
        sessionId: null,
        pendingSentAt: null,
        waitingNotified: false
    };
    writeContext(UNLOCK_WAIT_KEY, wait);
    return wait;
}

function matchesOurPending(pending, wait) {
    if (!pending || typeof pending !== "object" || Array.isArray(pending)) {
        return false;
    }
    if (
        pending.source !== "face" ||
        pending.command !== "UNLOCK" ||
        pending.scan_id !== wait.scanId ||
        typeof pending.request_id !== "string" ||
        !REQUEST_ID_RE.test(pending.request_id) ||
        typeof pending.session_id !== "string" ||
        !SESSION_ID_RE.test(pending.session_id) ||
        typeof pending.sent_at !== "number" ||
        !Number.isFinite(pending.sent_at) ||
        pending.sent_at < wait.intentAt
    ) {
        return false;
    }
    if (wait.requestId && pending.request_id !== wait.requestId) {
        return false;
    }
    if (wait.sessionId && pending.session_id !== wait.sessionId) {
        return false;
    }
    return true;
}

function matchesOurAck(lastAck, wait) {
    if (!lastAck || typeof lastAck !== "object" || Array.isArray(lastAck)) {
        return false;
    }
    if (
        lastAck.source !== "face" ||
        lastAck.command !== "UNLOCK" ||
        lastAck.scan_id !== wait.scanId ||
        typeof lastAck.request_id !== "string" ||
        !REQUEST_ID_RE.test(lastAck.request_id) ||
        typeof lastAck.session_id !== "string" ||
        !SESSION_ID_RE.test(lastAck.session_id) ||
        (lastAck.status !== "EXECUTED" && lastAck.status !== "REJECTED")
    ) {
        return false;
    }
    if (wait.requestId && lastAck.request_id !== wait.requestId) {
        return false;
    }
    if (wait.sessionId && lastAck.session_id !== wait.sessionId) {
        return false;
    }
    if (
        lastAck.received_at !== undefined &&
        (typeof lastAck.received_at !== "number" ||
            !Number.isFinite(lastAck.received_at) ||
            lastAck.received_at < wait.intentAt)
    ) {
        return false;
    }
    if (
        lastAck.roundtrip_ms !== undefined &&
        (typeof lastAck.roundtrip_ms !== "number" ||
            !Number.isFinite(lastAck.roundtrip_ms) ||
            lastAck.roundtrip_ms < 0 ||
            lastAck.roundtrip_ms >= UNLOCK_ACK_TIMEOUT_MS)
    ) {
        return false;
    }
    return true;
}

function matchesOurLastCommand(lastCommand, wait) {
    if (!lastCommand || typeof lastCommand !== "object" || Array.isArray(lastCommand)) {
        return false;
    }
    if (
        lastCommand.source !== "face" ||
        lastCommand.command !== "UNLOCK" ||
        lastCommand.scan_id !== wait.scanId
    ) {
        return false;
    }
    if (
        wait.requestId &&
        typeof lastCommand.request_id === "string" &&
        lastCommand.request_id !== wait.requestId
    ) {
        return false;
    }
    if (
        wait.sessionId &&
        typeof lastCommand.session_id === "string" &&
        lastCommand.session_id !== wait.sessionId
    ) {
        return false;
    }
    if (
        typeof lastCommand.sent_at === "number" &&
        Number.isFinite(lastCommand.sent_at) &&
        lastCommand.sent_at < wait.intentAt
    ) {
        return false;
    }
    return true;
}

function evaluateUnlockProgress(wait, snapshotState) {
    if (!wait) {
        return null;
    }
    const liveDash = readFlow(DASHBOARD_STATE_KEY);
    const s = snapshotState || liveDash;
    const who = wait.personId ? " (" + wait.personId + ")" : "";

    // 1. Correlated pending command in dashboard state
    if (s && matchesOurPending(s.pending, wait)) {
        wait.commandObserved = true;
        wait.requestId = s.pending.request_id;
        wait.sessionId = s.pending.session_id;
        wait.pendingSentAt = s.pending.sent_at;
        wait.deadlineAt = s.pending.sent_at + UNLOCK_ACK_TIMEOUT_MS;
        if (now >= wait.deadlineAt) {
            writeContext(UNLOCK_WAIT_KEY, null);
            return makeUiMessage(wait.clientId, "UNLOCK_TIMEOUT", {
                scan_id: wait.scanId,
                active: false,
                person_id: wait.personId,
                auto_unlock: true,
                message: "Đã nhận diện" + who + " nhưng quá 8 giây chưa nhận ESP32 ACK mở khóa."
            });
        }
        if (!wait.waitingNotified) {
            wait.waitingNotified = true;
            writeContext(UNLOCK_WAIT_KEY, wait);
            return makeUiMessage(wait.clientId, "UNLOCK_WAITING", {
                scan_id: wait.scanId,
                active: true,
                person_id: wait.personId,
                auto_unlock: true,
                expires_at: wait.deadlineAt,
                message: "Đã nhận diện" + who + " · Đang chờ ESP32 ACK mở khóa..."
            });
        }
        writeContext(UNLOCK_WAIT_KEY, wait);
        return null;
    }

    // 2. Correlated ESP32 ACK for exact same scan, actor, session, and request
    if (s && matchesOurAck(s.lastAck, wait)) {
        const ack = s.lastAck;
        writeContext(UNLOCK_WAIT_KEY, null);
        const ackReceivedAt =
            typeof ack.received_at === "number" && Number.isFinite(ack.received_at)
                ? ack.received_at
                : now;
        if (ackReceivedAt >= wait.deadlineAt) {
            return makeUiMessage(wait.clientId, "UNLOCK_TIMEOUT", {
                scan_id: wait.scanId,
                active: false,
                person_id: wait.personId,
                auto_unlock: true,
                message: "Đã nhận diện" + who + " nhưng quá 8 giây chưa nhận ESP32 ACK mở khóa."
            });
        }
        const ackDetail =
            typeof ack.reason === "string" && ack.reason.length > 0 ? ack.reason : ack.status;
        if (
            ack.status === "EXECUTED" &&
            (ack.phase === undefined || ack.phase === "ACK_EXECUTED")
        ) {
            const rtText =
                typeof ack.roundtrip_ms === "number" && Number.isFinite(ack.roundtrip_ms)
                    ? " (" + ack.roundtrip_ms + " ms)"
                    : "";
            return makeUiMessage(wait.clientId, "UNLOCK_CONFIRMED", {
                scan_id: wait.scanId,
                active: false,
                person_id: wait.personId,
                auto_unlock: true,
                detail: ackDetail,
                message: "ESP32 ACK EXECUTED · Đã thực thi lệnh mở khóa" + rtText
            });
        }
        return makeUiMessage(wait.clientId, "UNLOCK_REJECTED", {
            scan_id: wait.scanId,
            active: false,
            person_id: wait.personId,
            auto_unlock: true,
            detail: ackDetail,
            message: "Đã nhận diện" + who + " nhưng ESP32 từ chối mở khóa (" + ackDetail + ")"
        });
    }

    // 3. Structured terminal state on lastCommand for this exact scan (gate reject / timeout / offline)
    if (s && matchesOurLastCommand(s.lastCommand, wait)) {
        const cmd = s.lastCommand;
        if (cmd.phase === "GATE_REJECTED" || cmd.status === "REJECTED") {
            writeContext(UNLOCK_WAIT_KEY, null);
            const detail =
                (typeof cmd.detail === "string" && cmd.detail) ||
                (typeof cmd.reason === "string" && cmd.reason) ||
                "gate_rejected";
            return makeUiMessage(wait.clientId, "UNLOCK_REJECTED", {
                scan_id: wait.scanId,
                active: false,
                person_id: wait.personId,
                auto_unlock: true,
                detail: detail,
                message: "Đã nhận diện" + who + " nhưng chưa mở khóa: " + detail
            });
        }
        if (cmd.phase === "TIMEOUT" || cmd.status === "TIMEOUT") {
            writeContext(UNLOCK_WAIT_KEY, null);
            return makeUiMessage(wait.clientId, "UNLOCK_TIMEOUT", {
                scan_id: wait.scanId,
                active: false,
                person_id: wait.personId,
                auto_unlock: true,
                detail: typeof cmd.reason === "string" ? cmd.reason : "ack_timeout",
                message: "Đã nhận diện" + who + " nhưng quá 8 giây chưa nhận ESP32 ACK mở khóa."
            });
        }
        if (cmd.phase === "OFFLINE" || cmd.status === "OFFLINE") {
            writeContext(UNLOCK_WAIT_KEY, null);
            return makeUiMessage(wait.clientId, "UNLOCK_FAILED", {
                scan_id: wait.scanId,
                active: false,
                person_id: wait.personId,
                auto_unlock: true,
                detail: typeof cmd.reason === "string" ? cmd.reason : "device_offline",
                message: "ESP32 mất kết nối trước khi xác nhận ACK mở khóa."
            });
        }
    }

    // 4. Enforce 8-second ACK deadline
    if (now >= wait.deadlineAt) {
        writeContext(UNLOCK_WAIT_KEY, null);
        return makeUiMessage(wait.clientId, "UNLOCK_TIMEOUT", {
            scan_id: wait.scanId,
            active: false,
            person_id: wait.personId,
            auto_unlock: true,
            message: "Đã nhận diện" + who + " nhưng quá 8 giây chưa nhận ESP32 ACK mở khóa."
        });
    }

    // 5. Pending was observed earlier and cleared without a correlated ACK
    if (wait.commandObserved) {
        writeContext(UNLOCK_WAIT_KEY, null);
        return makeUiMessage(wait.clientId, "UNLOCK_FAILED", {
            scan_id: wait.scanId,
            active: false,
            person_id: wait.personId,
            auto_unlock: true,
            message: "Chưa nhận được ESP32 ACK khớp cho yêu cầu mở khóa này."
        });
    }

    // 6. Still waiting for command dispatch / ACK within budget
    if (!wait.waitingNotified) {
        wait.waitingNotified = true;
        writeContext(UNLOCK_WAIT_KEY, wait);
        return makeUiMessage(wait.clientId, "UNLOCK_WAITING", {
            scan_id: wait.scanId,
            active: true,
            person_id: wait.personId,
            auto_unlock: true,
            expires_at: wait.deadlineAt,
            message: "Đã nhận diện" + who + " · Đang chờ ESP32 ACK mở khóa..."
        });
    }
    return null;
}

if (!msg || typeof msg !== "object") {
    return null;
}

// 1. Guard / telemetry snapshot observation (optional tap)
if (
    msg.payload &&
    typeof msg.payload === "object" &&
    !Array.isArray(msg.payload) &&
    msg.payload.kind === "snapshot" &&
    msg.payload.state &&
    typeof msg.payload.state === "object"
) {
    let wait = loadUnlockWait();
    if (!wait) {
        const active = loadActiveScan();
        wait = promoteActiveIntentIfReady(active);
    }
    if (!wait) {
        return null;
    }
    const uiFeedback = evaluateUnlockProgress(wait, msg.payload.state);
    return uiFeedback ? [null, uiFeedback] : null;
}

// 2. 1-second clock tick: enforce 12s scan timeout and 8s unlock ACK budget
if (msg.topic === TICK_TOPIC) {
    let active = loadActiveScan();
    let wait = loadUnlockWait();
    if (!wait && active && active.intentAt !== undefined && active.intentAt !== null) {
        wait = promoteActiveIntentIfReady(active);
        active = null;
    }
    if (wait) {
        const uiFeedback = evaluateUnlockProgress(wait, null);
        if (uiFeedback) {
            return [null, uiFeedback];
        }
    }
    if (active && now >= active.expiresAt) {
        writeFlow(ACTIVE_SCAN_KEY, null);
        if (active.status === "RECOGNIZED") {
            const who = active.recognizedPersonId ? " (" + active.recognizedPersonId + ")" : "";
            return [
                null,
                makeUiMessage(active.clientId, "RECOGNIZED", {
                    scan_id: active.scanId,
                    active: false,
                    person_id: active.recognizedPersonId || null,
                    auto_unlock: autoUnlock,
                    message:
                        "Đã nhận diện gương mặt" +
                        who +
                        " (chưa tạo lệnh mở khóa — kiểm tra danh sách cho phép hoặc thời gian chờ)."
                })
            ];
        }
        return [
            null,
            makeUiMessage(active.clientId, "TIMEOUT", {
                scan_id: active.scanId,
                active: false,
                auto_unlock: autoUnlock,
                message: active.status === "REQUESTED"
                    ? "Chưa nhận được phản hồi từ dịch vụ nhận diện. Kiểm tra W12 và kết nối MQTT rồi thử lại."
                    : "Hết thời gian chờ nhận diện (12 giây)."
            })
        ];
    }
    return null;
}

// 3. UI start / cancel requests scoped by msg._client.socketId
if (msg.topic === UI_REQUEST_TOPIC) {
    const socketId = getClientSocketId(msg);
    if (!socketId) {
        return null;
    }
    const body =
        msg.payload && typeof msg.payload === "object" && !Array.isArray(msg.payload)
            ? msg.payload
            : null;
    const action = body && typeof body.action === "string" ? body.action.trim() : "";
    if (action !== "start" && action !== "cancel") {
        return null;
    }

    let active = loadActiveScan();
    let wait = loadUnlockWait();
    if (!wait && active && active.intentAt !== undefined && active.intentAt !== null) {
        wait = promoteActiveIntentIfReady(active);
        active = null;
    }
    if (active && now >= active.expiresAt) {
        writeFlow(ACTIVE_SCAN_KEY, null);
        active = null;
    }
    if (wait && now >= wait.deadlineAt) {
        writeContext(UNLOCK_WAIT_KEY, null);
        wait = null;
    }

    if (action === "start") {
        if (active) {
            if (active.clientId === socketId) {
                return [
                    null,
                    makeUiMessage(socketId, active.status || "REQUESTED", {
                        scan_id: active.scanId,
                        active: true,
                        person_id: active.recognizedPersonId || null,
                        auto_unlock: autoUnlock,
                        expires_at: active.expiresAt,
                        message: statusMessageForActive(
                            active.status || "REQUESTED",
                            active.recognizedPersonId
                        )
                    })
                ];
            }
            return [
                null,
                makeUiMessage(socketId, "BUSY", {
                    scan_id: null,
                    active: false,
                    auto_unlock: autoUnlock,
                    message: "Đang có phiên nhận diện khác hoạt động, vui lòng thử lại sau."
                })
            ];
        }
        if (wait) {
            if (wait.clientId === socketId) {
                return [
                    null,
                    makeUiMessage(socketId, "UNLOCK_WAITING", {
                        scan_id: wait.scanId,
                        active: true,
                        person_id: wait.personId,
                        auto_unlock: true,
                        expires_at: wait.deadlineAt,
                        message: "Đã nhận diện · Đang chờ ESP32 xác nhận mở khóa..."
                    })
                ];
            }
            return [
                null,
                makeUiMessage(socketId, "BUSY", {
                    scan_id: null,
                    active: false,
                    auto_unlock: autoUnlock,
                    message: "Đang chờ xác nhận mở khóa từ phiên trước, vui lòng thử lại sau."
                })
            ];
        }

        const scanId = generateScanId();
        const expiresAt = now + SCAN_DURATION_MS;

        const nextScan = {
            scanId: scanId,
            cameraId: expectedCameraId,
            clientId: socketId,
            startedAt: now,
            expiresAt: expiresAt,
            status: "REQUESTED",
            intentAt: null,
            intentPersonId: null,
            dispatchedRequestId: null,
            recognizedAt: null,
            recognizedPersonId: null
        };
        writeFlow(ACTIVE_SCAN_KEY, nextScan);

        const mqttReq = makeMqttCommand("face_scan_request", scanId, expectedCameraId, expiresAt);
        const uiReq = makeUiMessage(socketId, "REQUESTED", {
            scan_id: scanId,
            active: true,
            auto_unlock: autoUnlock,
            expires_at: expiresAt,
            message: "Đã gửi yêu cầu nhận diện gương mặt..."
        });
        return [mqttReq, uiReq];
    }

    // action === "cancel"
    if (active) {
        if (active.clientId !== socketId) {
            return null;
        }
        writeFlow(ACTIVE_SCAN_KEY, null);
        writeContext(UNLOCK_WAIT_KEY, null);
        const cancelExpiresAt = Math.min(active.expiresAt, now + SCAN_DURATION_MS);
        const mqttCancel =
            cancelExpiresAt > now
                ? makeMqttCommand("face_scan_cancel", active.scanId, active.cameraId, cancelExpiresAt)
                : null;
        const uiCancel = makeUiMessage(socketId, "CANCELLED", {
            scan_id: active.scanId,
            active: false,
            auto_unlock: autoUnlock,
            message: "Đã hủy phiên nhận diện gương mặt."
        });
        return [mqttCancel, uiCancel];
    }
    return null;
}

// 4. W12 private scan status MQTT message
if (msg.topic === SCAN_STATUS_TOPIC) {
    if (msg.retain === true || msg.retain === "true" || msg.retain === 1) {
        return null;
    }
    const data = parseJsonObject(msg.payload);
    if (!data) {
        return null;
    }
    if (
        data.type !== "face_scan_status" ||
        typeof data.status !== "string" ||
        !VALID_W12_STATUSES.has(data.status) ||
        typeof data.scan_id !== "string" ||
        !SCAN_ID_RE.test(data.scan_id) ||
        typeof data.camera_id !== "string" ||
        data.camera_id !== expectedCameraId
    ) {
        return null;
    }
    const statusTs = parseIsoUtcMs(data.timestamp);
    if (!Number.isFinite(statusTs)) {
        return null;
    }
    const ageMs = now - statusTs;
    if (ageMs > STATUS_MAX_AGE_MS || ageMs < -STATUS_MAX_FUTURE_MS) {
        return null;
    }

    let personId = null;
    if (data.person_id !== undefined && data.person_id !== null) {
        if (
            data.status !== "RECOGNIZED" ||
            typeof data.person_id !== "string" ||
            !PERSON_ID_RE.test(data.person_id)
        ) {
            return null;
        }
        personId = data.person_id;
    }

    const wait = loadUnlockWait();
    const active = loadActiveScan();
    if (!active) {
        if (wait && wait.scanId === data.scan_id && data.status === "RECOGNIZED") {
            if (personId && !wait.personId) {
                wait.personId = personId;
                writeContext(UNLOCK_WAIT_KEY, wait);
            }
            return null;
        }
        return null;
    }

    if (
        active.scanId !== data.scan_id ||
        active.cameraId !== data.camera_id ||
        now >= active.expiresAt
    ) {
        return null;
    }

    if (data.status === "STARTED") {
        if (active.status !== "REQUESTED") {
            return null;
        }
        active.status = "STARTED";
        writeFlow(ACTIVE_SCAN_KEY, active);
        return [
            null,
            makeUiMessage(active.clientId, "STARTED", {
                scan_id: active.scanId,
                active: true,
                auto_unlock: autoUnlock,
                expires_at: active.expiresAt,
                message: "Đang quét gương mặt trên camera..."
            })
        ];
    }

    if (data.status === "RECOGNIZED") {
        active.recognizedAt = now;
        active.recognizedPersonId = personId;
        if (!autoUnlock) {
            writeFlow(ACTIVE_SCAN_KEY, null);
            writeContext(UNLOCK_WAIT_KEY, null);
            return [
                null,
                makeUiMessage(active.clientId, "RECOGNIZED", {
                    scan_id: active.scanId,
                    active: false,
                    person_id: personId,
                    auto_unlock: false,
                    message: statusMessageForTerminal("RECOGNIZED", personId)
                })
            ];
        }

        if (active.intentAt !== undefined && active.intentAt !== null) {
            const promoted = promoteActiveIntentIfReady(active);
            const uiFeedback = evaluateUnlockProgress(promoted, null);
            return uiFeedback ? [null, uiFeedback] : null;
        }

        active.status = "RECOGNIZED";
        active.expiresAt = Math.min(active.expiresAt, now + RECOGNIZED_GRACE_MS);
        writeFlow(ACTIVE_SCAN_KEY, active);
        return [
            null,
            makeUiMessage(active.clientId, "RECOGNIZED", {
                scan_id: active.scanId,
                active: true,
                person_id: personId,
                auto_unlock: true,
                expires_at: active.expiresAt,
                message: statusMessageForActive("RECOGNIZED", personId)
            })
        ];
    }

    // Terminal statuses: TIMEOUT, CAMERA_ERROR, CANCELLED, MODEL_ERROR
    writeFlow(ACTIVE_SCAN_KEY, null);
    writeContext(UNLOCK_WAIT_KEY, null);
    return [
        null,
        makeUiMessage(active.clientId, data.status, {
            scan_id: active.scanId,
            active: false,
            auto_unlock: autoUnlock,
            message: statusMessageForTerminal(data.status, null)
        })
    ];
}

return null;
