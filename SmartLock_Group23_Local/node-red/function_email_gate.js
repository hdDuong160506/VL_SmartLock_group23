// SmartLock Group23: accept only known alert events on local trusted topics.
// Config is enabled manually after the Gmail SMTP node has credentials.
const MAIL_ENABLE = String(env.get('SMARTLOCK_EMAIL_ENABLED') || '').toLowerCase() === 'true';
if (!MAIL_ENABLE) { return null; }
const TOPIC_EVENTS = 'smartlock/hoc_duong/esp32_door_01/events';
const TOPIC_FACE = 'smartlock/group23/private/face_event';
const TOPIC_OFFLINE = '__smartlock_alert_offline';
const DEVICE = 'esp32_door_01';
const now = Date.now();
const MAX_EVENT_BYTES = 4096;
const MAX_HOUR = 10;
if (!msg || typeof msg !== 'object' || msg.retain === true || msg.retain === 'true' || msg.retain === 1) return null;
const topic = typeof msg.topic === 'string' ? msg.topic : '';
if (![TOPIC_EVENTS, TOPIC_FACE, TOPIC_OFFLINE].includes(topic)) return null;
function parse(raw) {
  if (raw === null || raw === undefined) return null;
  let obj = raw;
  if (typeof Buffer !== 'undefined' && Buffer.isBuffer(raw)) {
    if (raw.length > MAX_EVENT_BYTES) return null;
    obj = raw.toString('utf8');
  }
  if (typeof obj === 'string') {
    if (obj.length > MAX_EVENT_BYTES) return null;
    try { obj = JSON.parse(obj); } catch (e) { return null; }
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return null;
  return obj;
}
function text(v, maxLength) {
  if (typeof v !== 'string') return '';
  return v.replace(/[\r\n\t\u0000-\u001f\u007f]/g, ' ').trim().slice(0, maxLength);
}
const p = parse(msg.payload);
if (!p) return null;
let state = context.get('state') || { last:{}, sent:[], face:null };
if (!state.last || typeof state.last !== 'object') state.last = {};
if (!Array.isArray(state.sent)) state.sent = [];
const RECENT_WINDOW = 3600000;
state.sent = state.sent.filter(ts => Number.isFinite(ts) && ts >= now - RECENT_WINDOW && ts <= now);
let event = null;
let key = '';
let cooldown = 0;
if (topic === TOPIC_EVENTS) {
  if (p.device_id !== DEVICE || typeof p.event !== 'string') return null;
  const definitions = {
    forced_entry: {title:'PHAT HIEN MO CUA BAT THUONG',severity:'critical',cooldown:60000},
    tamper_vibration: {title:'PHAT HIEN RUNG BAT THUONG',severity:'critical',cooldown:180000},
    rfid_denied_offline: {title:'RFID BI TU CHOI KHI MAT KET NOI',severity:'warning',cooldown:120000},
    rfid_denied: {title:'RFID BI TU CHOI',severity:'warning',cooldown:120000},
    access_denied: {title:'TRUY CAP BI TU CHOI',severity:'warning',cooldown:120000},
    lock_rejected_door_open: {title:'TU CHOI KHOA VI CUA DANG MO',severity:'warning',cooldown:120000},
    unlock_rejected_door_open: {title:'TU CHOI MO KHOA VI CUA DANG MO',severity:'warning',cooldown:120000}
  };
  const name = p.event;
  const cfg = Object.prototype.hasOwnProperty.call(definitions,name) ? definitions[name] : null;
  if (!cfg) return null; // rfid_scan and other routine events are NOT security incidents.
  key = 'event:' + name;
  cooldown = cfg.cooldown;
  event = {
    event_type:name, title:cfg.title, severity:cfg.severity, device_id:DEVICE,
    source:text(p.source,64), detail:text(p.detail,180),
    uid:typeof p.uid === 'string' && /^[A-Fa-f0-9]{8,20}$/.test(p.uid) ? p.uid.toUpperCase() : '',
    door_state: ['open','closed'].includes(p.door_state) ? p.door_state : 'unknown',
    lock_state: ['locked','unlocked'].includes(p.lock_state) ? p.lock_state : 'unknown',
    event_uptime_sec:Number.isSafeInteger(p.event_uptime_sec) && p.event_uptime_sec >= 0 ? p.event_uptime_sec : null,
    buffered:p.buffered === true,
    observed_at:now
  };
} else if (topic === TOPIC_FACE) {
  // Trusted Face AI event schema. 3 UNKNOWN frames are required; single frames are ignored.
  if (p.type !== 'face_event' || p.source !== 'esp32_camera' || p.camera_id !== 'ov3660' || p.door_action !== 'NONE') return null;
  if (typeof p.session_id !== 'string' || !/^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$/.test(p.session_id)) return null;
  if (!Number.isSafeInteger(p.frame_seq) || p.frame_seq <= 0) return null;
  const eventMs = typeof p.timestamp === 'string' ? Date.parse(p.timestamp) : NaN;
  if (!Number.isFinite(eventMs) || Math.abs(now - eventMs) > 15000) return null;
  if (['NO_FACE','RECOGNIZED','MULTIPLE_FACES','ERROR'].includes(p.result)) {
    state.face = null;
    context.set('state',state);
    return null;
  }
  if (p.result !== 'UNKNOWN' || p.face_count !== 1 || p.person_id !== null) return null;
  const prev = state.face;
  const continuous = prev && prev.session_id === p.session_id && prev.camera_id === p.camera_id &&
    p.frame_seq === prev.frame_seq + 1 && now >= prev.last_ms && now - prev.last_ms < 4000;
  const count = continuous ? prev.count + 1 : 1;
  state.face = {session_id:p.session_id,camera_id:p.camera_id,frame_seq:p.frame_seq,last_ms:now,count};
  context.set('state',state);
  if (count < 3) return null;
  key = 'face:unknown';
  cooldown = 600000;
  event = {event_type:'face_unknown_repeated',title:'PHAT HIEN KHUON MAT CHUA DANG KY',severity:'warning',
    device_id:'ov3660',source:'face_ai',detail:'Co it nhat 3 khung hinh UNKNOWN lien tiep (khong tu dong mo khoa).',
    uid:'',door_state:'unknown',lock_state:'unknown',event_uptime_sec:null,buffered:false,observed_at:now};
} else if (topic === TOPIC_OFFLINE) {
  if (msg._smartlock_internal_alert !== true || p.device_id !== DEVICE || p.event !== 'telemetry_timeout') return null;
  key = 'monitor:offline';
  cooldown = 1800000;
  event = {event_type:'telemetry_timeout',title:'KHONG NHAN DUOC TELEMETRY TU ESP32',severity:'warning',
    device_id:DEVICE,source:'node-red',detail:'Khong nhan telemetry moi qua MQTT hon 120 giay. Kiem tra mang, broker va nguon dien; chua ket luan thiet bi hong.',
    uid:'',door_state:'unknown',lock_state:'unknown',event_uptime_sec:null,buffered:false,observed_at:now};
}
if (!event) return null;
const last = state.last[key];
if (Number.isFinite(last) && now - last >= 0 && now - last < cooldown) { context.set('state',state); return null; }
if (state.sent.length >= MAX_HOUR) { node.warn('Email hourly safety limit reached (10/hour)'); context.set('state',state); return null; }
// Reserve cooldown on attempt, not delivery. This avoids email storms if SMTP rejects the request.
state.last[key] = now;
state.sent.push(now);
context.set('state',state);
return {topic:'__smartlock_alert_ready',payload:event};
