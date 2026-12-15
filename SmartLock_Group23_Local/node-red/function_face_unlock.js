const STATE_KEY = "smartlockFaceUnlockState";
const ACTIVE_SCAN_KEY = "sl23_active_face_scan";
const DEFAULT_CAMERA_ID = "ov3660";
const DEFAULT_TRUSTED_TOPIC = "smartlock/group23/private/face_event";
const MAX_AGE_MS = 5000;
const MAX_FUTURE_MS = 2000;
const MAX_FRAME_GAP_MS = 4000;
const COOLDOWN_MS = 8000;
const REQUIRED_MATCH_STREAK = 3;
const REQUIRED_NO_FACE_STREAK = 2;
const MAX_RECENT_SESSIONS = 32;

const SESSION_ID_RE = /^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$/;
const SCAN_ID_RE = /^[0-9a-f]{24,32}$/;
const ISO_UTC_RE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(?:Z|\+00:00)$/;
const PRIVATE_TOPIC_RE = /^smartlock\/group23\/private\/[^/\s+#\0]+(?:\/[^/\s+#\0]+)*$/;
const KNOWN_RESULTS = new Set(["RECOGNIZED", "UNKNOWN", "NO_FACE", "MULTIPLE_FACES", "ERROR"]);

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

function isAllowedPrivateTopic(topic) {
    return typeof topic === "string" && PRIVATE_TOPIC_RE.test(topic);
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

function parseAllowedIds(raw) {
    const ids = new Set();
    if (typeof raw !== "string") {
        return ids;
    }
    const parts = raw.split(",");
    for (let i = 0; i < parts.length; i += 1) {
        const id = parts[i].trim();
        if (id.length > 0) {
            ids.add(id);
        }
    }
    return ids;
}

function loadState() {
    const saved = context.get(STATE_KEY);
    if (saved && typeof saved === "object" && !Array.isArray(saved)) {
        if (!Array.isArray(saved.recentSessions)) {
            saved.recentSessions = [];
        }
        if (!Array.isArray(saved.grantedScanIds)) {
            saved.grantedScanIds = [];
        }
        if (saved.activeScanId === undefined) {
            saved.activeScanId = null;
        }
        return saved;
    }
    return {
        sessionId: null,
        lastSeq: 0,
        lastEventMs: null,
        lastReceivedMs: null,
        matchPerson: null,
        matchStreak: 0,
        noFaceStreak: 0,
        latched: false,
        lastIntentMs: null,
        recentSessions: [],
        activeScanId: null,
        grantedScanIds: []
    };
}

function resetStreaks(state) {
    state.matchPerson = null;
    state.matchStreak = 0;
    state.noFaceStreak = 0;
}

const autoUnlock = readEnv("SMARTLOCK_FACE_AUTO_UNLOCK");
if (autoUnlock !== true && autoUnlock !== "true") {
    return null;
}

if (!msg || typeof msg !== "object") {
    return null;
}
if (msg.retain === true || msg.retain === "true" || msg.retain === 1) {
    return null;
}

const rawTopic = readEnv("SMARTLOCK_FACE_TRUSTED_TOPIC");
const trustedTopic =
    rawTopic === undefined || rawTopic === null || rawTopic === ""
        ? DEFAULT_TRUSTED_TOPIC
        : rawTopic;
if (!isAllowedPrivateTopic(trustedTopic) || msg.topic !== trustedTopic) {
    return null;
}

const payload = msg.payload;
if (
    !payload ||
    typeof payload !== "object" ||
    Array.isArray(payload) ||
    (typeof Buffer !== "undefined" && Buffer.isBuffer(payload))
) {
    return null;
}

const rawCameraId = readEnv("SMARTLOCK_FACE_CAMERA_ID");
const expectedCameraId =
    typeof rawCameraId === "string" && rawCameraId.trim() !== ""
        ? rawCameraId.trim()
        : DEFAULT_CAMERA_ID;

if (
    payload.type !== "face_event" ||
    payload.source !== "esp32_camera" ||
    payload.camera_id !== expectedCameraId ||
    payload.door_action !== "NONE" ||
    typeof payload.session_id !== "string" ||
    !SESSION_ID_RE.test(payload.session_id) ||
    typeof payload.frame_seq !== "number" ||
    !Number.isSafeInteger(payload.frame_seq) ||
    payload.frame_seq <= 0 ||
    typeof payload.result !== "string" ||
    !KNOWN_RESULTS.has(payload.result)
) {
    return null;
}

const nowMs = typeof Date.now === "function" ? Date.now() : new Date().getTime();
const eventMs = parseIsoUtcMs(payload.timestamp);
if (!Number.isFinite(nowMs) || !Number.isFinite(eventMs)) {
    return null;
}
const ageMs = nowMs - eventMs;
if (ageMs > MAX_AGE_MS || ageMs < -MAX_FUTURE_MS) {
    return null;
}

// On-demand scan gate is ALWAYS active (SMARTLOCK_FACE_REQUIRE_SCAN cannot be bypassed).
const scanGateActive = true;

let activeScan = null;
let currentScanId = null;

if (scanGateActive) {
    if (typeof payload.scan_id !== "string" || !SCAN_ID_RE.test(payload.scan_id)) {
        return null;
    }
    const candidate = readFlow(ACTIVE_SCAN_KEY);
    if (
        !candidate ||
        typeof candidate !== "object" ||
        Array.isArray(candidate) ||
        typeof candidate.scanId !== "string" ||
        !SCAN_ID_RE.test(candidate.scanId) ||
        candidate.scanId !== payload.scan_id ||
        typeof candidate.expiresAt !== "number" ||
        !Number.isFinite(candidate.expiresAt) ||
        nowMs >= candidate.expiresAt ||
        candidate.cancelled === true ||
        candidate.ended === true
    ) {
        return null;
    }
    const activeCameraId =
        candidate.cameraId !== undefined ? candidate.cameraId : candidate.camera_id;
    if (activeCameraId !== undefined && activeCameraId !== expectedCameraId) {
        return null;
    }
    activeScan = candidate;
    currentScanId = payload.scan_id;
}

const allowedIds = parseAllowedIds(readEnv("SMARTLOCK_FACE_ALLOWED_IDS"));
let eventKind = "OTHER";
let matchedPersonId = null;

if (payload.result === "NO_FACE") {
    if (payload.face_count !== 0 || payload.person_id !== null) {
        return null;
    }
    eventKind = "NO_FACE";
} else if (payload.result === "RECOGNIZED") {
    if (
        typeof payload.face_count !== "number" ||
        !Number.isSafeInteger(payload.face_count) ||
        payload.face_count < 1
    ) {
        return null;
    }
    if (payload.face_count === 1) {
        if (
            typeof payload.person_id !== "string" ||
            payload.person_id.length === 0 ||
            typeof payload.distance !== "number" ||
            !Number.isFinite(payload.distance) ||
            payload.distance < 0 ||
            typeof payload.threshold !== "number" ||
            !Number.isFinite(payload.threshold) ||
            payload.threshold <= 0
        ) {
            return null;
        }
        if (allowedIds.has(payload.person_id) && payload.distance <= payload.threshold) {
            eventKind = "MATCH";
            matchedPersonId = payload.person_id;
        }
    }
} else if (
    payload.face_count !== undefined &&
    payload.face_count !== null &&
    (typeof payload.face_count !== "number" ||
        !Number.isSafeInteger(payload.face_count) ||
        payload.face_count < 0)
) {
    return null;
}

const state = loadState();
const sessionId = payload.session_id;
const frameSeq = payload.frame_seq;

if (state.sessionId === sessionId) {
    if (frameSeq <= state.lastSeq) {
        return null;
    }
    const seqGap = frameSeq > state.lastSeq + 1;
    const timeGap =
        state.lastEventMs !== null &&
        (Math.abs(eventMs - state.lastEventMs) > MAX_FRAME_GAP_MS ||
            nowMs - state.lastReceivedMs > MAX_FRAME_GAP_MS);
    if (seqGap || timeGap) {
        resetStreaks(state);
    }
} else {
    if (state.recentSessions.indexOf(sessionId) !== -1) {
        return null;
    }
    if (state.sessionId !== null) {
        state.recentSessions.push(state.sessionId);
        while (state.recentSessions.length > MAX_RECENT_SESSIONS) {
            state.recentSessions.shift();
        }
    }
    state.sessionId = sessionId;
    resetStreaks(state);
}

if (scanGateActive && state.activeScanId !== currentScanId) {
    state.activeScanId = currentScanId;
    state.latched = false;
    resetStreaks(state);
}

state.lastSeq = frameSeq;
state.lastEventMs = eventMs;
state.lastReceivedMs = nowMs;

let output = null;

if (eventKind === "NO_FACE") {
    state.matchPerson = null;
    state.matchStreak = 0;
    state.noFaceStreak += 1;
    if (state.latched && state.noFaceStreak >= REQUIRED_NO_FACE_STREAK) {
        state.latched = false;
        state.noFaceStreak = 0;
    }
} else if (eventKind === "MATCH") {
    state.noFaceStreak = 0;
    const alreadyGrantedForScan =
        scanGateActive &&
        (state.grantedScanIds.indexOf(currentScanId) !== -1 ||
            (activeScan && activeScan.intentAt !== undefined && activeScan.intentAt !== null));
    if (!state.latched && !alreadyGrantedForScan) {
        if (state.matchPerson === matchedPersonId) {
            state.matchStreak += 1;
        } else {
            state.matchPerson = matchedPersonId;
            state.matchStreak = 1;
        }
        const cooldownElapsed =
            state.lastIntentMs === null || nowMs - state.lastIntentMs >= COOLDOWN_MS;
        if (state.matchStreak >= REQUIRED_MATCH_STREAK && cooldownElapsed) {
            state.latched = true;
            state.lastIntentMs = nowMs;
            resetStreaks(state);
            if (scanGateActive) {
                state.grantedScanIds.push(currentScanId);
                while (state.grantedScanIds.length > MAX_RECENT_SESSIONS) {
                    state.grantedScanIds.shift();
                }
                activeScan.intentAt = nowMs;
                activeScan.intentPersonId = matchedPersonId;
                writeFlow(ACTIVE_SCAN_KEY, activeScan);
            }
            output = {
                payload: {
                    action: "command",
                    command: "UNLOCK",
                    scan_id: currentScanId
                },
                smartlockOrigin: "face"
            };
        }
    } else {
        state.matchPerson = null;
        state.matchStreak = 0;
    }
} else {
    resetStreaks(state);
}

context.set(STATE_KEY, state);
return output;
