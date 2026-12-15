// Smart Lock Group 23 — Supabase RFID lookup result -> decision intent + local audit + safe report.
// Never publish directly to MQTT or include secrets/headers in outputs.
const DEVICE_ID = 'esp32_door_01';
const TOPIC_EVENTS = 'smartlock/hoc_duong/esp32_door_01/events';
const UID_RE = /^(?:[0-9A-F]{8}|[0-9A-F]{14}|[0-9A-F]{20})$/;
const SESSION_HEX_RE = /^[0-9a-f]{32}$/;
const RFID_EVENT_ID_RE = /^([0-9a-f]{32})-([0-9]{1,20})$/;

const r = msg._sb && msg._sb.record;
const rfid = msg._sb && msg._sb.rfid;
if (!r || typeof r !== 'object' || r.event_type !== 'rfid_scan' || r.device_id !== DEVICE_ID) return null;
if (r.buffered === true || typeof r.uid !== 'string' || !UID_RE.test(r.uid)) return null;
if (!rfid || typeof rfid !== 'object') return null;
if (typeof rfid.sessionId !== 'string' || !SESSION_HEX_RE.test(rfid.sessionId)) return null;
const evtMatch = typeof rfid.eventId === 'string' ? RFID_EVENT_ID_RE.exec(rfid.eventId) : null;
if (!evtMatch || evtMatch[1] !== rfid.sessionId) return null;
if (!Number.isSafeInteger(rfid.scanUptimeMs) || rfid.scanUptimeMs < 0) return null;

const rfidMeta = {
  eventId: rfid.eventId,
  sessionId: rfid.sessionId,
  scanUptimeMs: rfid.scanUptimeMs
};

const status = Number(msg.statusCode || 0);
let rows = msg.payload;
let payloadMalformed = false;
if (typeof rows === 'string') {
  try { rows = JSON.parse(rows); } catch (e) { rows = null; payloadMalformed = true; }
}
if (status === 200) {
  if (!Array.isArray(rows) || rows.length > 1) {
    payloadMalformed = true;
  } else if (rows.length === 1 && (!rows[0] || typeof rows[0] !== 'object' || Array.isArray(rows[0]))) {
    payloadMalformed = true;
  }
}

const enabledFlag = env.get('SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED');
const unlockEnabled = (enabledFlag === true || enabledFlag === 'true');
const accepted = !!(
  status === 200 &&
  !payloadMalformed &&
  Array.isArray(rows) &&
  rows.length === 1 &&
  rows[0].uid === r.uid &&
  rows[0].enabled === true
);
const doorClosed = (r.door_state === 'closed');
const acceptedAndClosed = accepted && doorClosed;

const reason = status !== 200
  ? ('Không xác thực được (Supabase HTTP ' + status + ')')
  : payloadMalformed
    ? 'Phản hồi Supabase không hợp lệ'
    : !accepted
      ? 'UID chưa được cấp quyền hoặc bị vô hiệu'
      : !doorClosed
        ? 'Reed chưa xác nhận cửa CLOSED'
        : 'UID hợp lệ';

const auditEvent = acceptedAndClosed ? 'rfid_authorized' : 'access_denied';
const evt = {
  device_id: r.device_id,
  event: auditEvent,
  source: 'supabase_authorizer',
  detail: reason,
  uid: r.uid,
  door_state: r.door_state,
  lock_state: r.lock_state,
  event_uptime_sec: r.event_uptime_sec,
  buffered: false
};
const auditRecord = {
  event_key: 'auth_' + r.device_id + '_' + rfidMeta.eventId + '_' + auditEvent,
  device_id: r.device_id,
  event_type: auditEvent,
  severity: acceptedAndClosed ? 'info' : 'warning',
  source: 'supabase_authorizer',
  detail: reason,
  uid: r.uid,
  person_id: null,
  door_state: r.door_state,
  lock_state: r.lock_state,
  event_uptime_sec: r.event_uptime_sec,
  buffered: false,
  image_path: null
};

const audit = {
  topic: TOPIC_EVENTS,
  retain: false,
  payload: evt,
  _sb: { record: auditRecord }
};

const commandIntent = acceptedAndClosed && unlockEnabled
  ? {
      smartlockOrigin: 'rfid',
      rfid: rfidMeta,
      payload: { action: 'command', command: 'UNLOCK' }
    }
  : (!acceptedAndClosed
      ? {
          smartlockOrigin: 'rfid',
          rfid: rfidMeta,
          payload: { action: 'command', command: 'DENY' }
        }
      : null);

const report = {
  payload: {
    uid: r.uid,
    allowed: acceptedAndClosed,
    unlock_requested: !!(acceptedAndClosed && unlockEnabled),
    deny_requested: !acceptedAndClosed,
    event_id: rfidMeta.eventId,
    reason,
    status
  }
};

return [commandIntent, audit, report];
