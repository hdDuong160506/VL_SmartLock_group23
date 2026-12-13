const STATE_KEY = "smartlockFaceUnlockState";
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
        recentSessions: []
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
    if (!state.latched) {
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
            output = {
                payload: {
                    action: "command",
                    command: "UNLOCK"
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
