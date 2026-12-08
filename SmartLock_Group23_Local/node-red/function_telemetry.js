const PREFIX = "smartlock/group23/duong2026/demo/";
const TIMEOUT_MS = 8000;
const HEARTBEAT_TIMEOUT_MS = 60000;
const now = Date.now();
let s = flow.get('sl23_dashboard_state') || {
  online:false, availability:'UNKNOWN', lastHeartbeatTs:null,
  door:'UNKNOWN', servoTarget:null, servoMeasured:'NOT_MEASURED',
  bolt:'UNKNOWN', pending:null, lastResult:'Đang khởi tạo',
  lastRoundtrip:null, updatedAt:null, logs:[]
};
function log(text) {
  s.logs.unshift({ time:new Date(now).toLocaleTimeString('vi-VN'), message:text });
  s.logs = s.logs.slice(0,30);
}
function asText(v) { return Buffer.isBuffer(v) ? v.toString('utf8') : String(v || ''); }
function asObject(v) {
  if (v && typeof v === 'object' && !Buffer.isBuffer(v)) return v;
  try { return JSON.parse(asText(v)); } catch(e) { return null; }
}
const topic = String(msg.topic || '');
if (topic === PREFIX + 'availability') {
  const status = asText(msg.payload).trim().toUpperCase();
  if (status === 'OFFLINE') {
    if (s.online) log('ESP32 mất kết nối (MQTT LWT)');
    s.online = false;
    s.availability = 'OFFLINE';
    // Khong coi du lieu cu la trang thai hien tai neu ESP32 da ngat.
    s.door = 'UNKNOWN';
    s.servoTarget = null;
  } else if (status === 'ONLINE') {
    s.availability = 'ONLINE';
    // Retained ONLINE một mình chưa chứng minh thiết bị đang sống.
    s.online = Number.isFinite(s.lastHeartbeatTs) &&
      now - s.lastHeartbeatTs <= HEARTBEAT_TIMEOUT_MS;
  }
} else if (topic === PREFIX + 'heartbeat') {
  if (asText(msg.payload).trim() === 'ALIVE') {
    const wasOnline = s.online;
    s.lastHeartbeatTs = now;
    s.availability = 'ONLINE';
    s.online = true;
    if (!wasOnline) log('ESP32 ONLINE (đã nhận heartbeat)');
  }
} else if (topic === PREFIX + 'lock_state') {
  const data = asObject(msg.payload);
  if (data && data.type === 'lock_state' && data.source === 'esp32' &&
      ['OPEN','CLOSED'].includes(data.door_state) &&
      Number.isFinite(data.servo_target_angle) &&
      data.servo_position === 'NOT_MEASURED' &&
      data.bolt_state === 'UNKNOWN') {
    const changed = s.door !== data.door_state;
    s.door = data.door_state;
    s.servoTarget = data.servo_target_angle;
    s.servoMeasured = data.servo_position;
    s.bolt = data.bolt_state;
    if (changed) log('Cửa: ' + (s.door === 'OPEN' ? 'MỞ' : 'ĐÓNG'));
    if (data.event === 'COMMAND_ACCEPTED') {
      log('ESP32 đã nhận lệnh, góc mục tiêu ' + data.servo_target_angle + '°');
    }
  }
} else if (topic === PREFIX + 'status') {
  const ack = asObject(msg.payload);
  if (ack && ack.type === 'ack' && ack.source === 'esp32' &&
      ack.status === 'ACCEPTED' && typeof ack.request_id === 'string' &&
      (ack.command === 'LOCK' || ack.command === 'UNLOCK')) {
    const pending = s.pending;
    if (pending && pending.request_id === ack.request_id &&
        pending.command === ack.command) {
      const elapsed = now - pending.sent_at;
      if (elapsed >= 0 && elapsed < TIMEOUT_MS) {
        s.lastRoundtrip = elapsed;
        s.lastResult = 'ACK_MATCHED · ' + ack.command + ' · ' + elapsed + ' ms';
        s.pending = null;
        log(s.lastResult);
      } else {
        s.lastResult = 'TIMEOUT · ' + pending.command;
        s.pending = null;
        log('Từ chối ACK quá hạn (' + elapsed + ' ms)');
      }
    }
    // ACK của flow W05 khác không phải ACK của Dashboard này.
  }
}
// Tick chạy 1 giây một lần, ngăn bỏ sót timeout và mất heartbeat.
if (s.pending && now - s.pending.sent_at >= TIMEOUT_MS) {
  s.lastResult = 'TIMEOUT · ' + s.pending.command + ' · 8 giây';
  log('TIMEOUT ' + s.pending.command + ' (' + s.pending.request_id + ')');
  s.pending = null;
}
if (s.online && Number.isFinite(s.lastHeartbeatTs) &&
    now - s.lastHeartbeatTs >= HEARTBEAT_TIMEOUT_MS) {
  s.online = false;
  s.availability = 'OFFLINE';
  s.door = 'UNKNOWN';
  s.servoTarget = null;
  log('ESP32 OFFLINE (Watchdog: mất ALIVE 60 giây)');
}
s.updatedAt = new Date(now).toISOString();
flow.set('sl23_dashboard_state', s);
return { payload: { kind:'snapshot', state:s } };
