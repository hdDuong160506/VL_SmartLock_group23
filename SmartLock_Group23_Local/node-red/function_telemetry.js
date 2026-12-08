const PREFIX = "smartlock/group23/duong2026/demo/";
const REAL_PREFIX = "smartlock/hoc_duong/esp32_door_01/";
const REAL_DEVICE_ID = "esp32_door_01";
const TIMEOUT_MS = 8000;
const HEARTBEAT_TIMEOUT_MS = 60000;
const now = Date.now();
const rawEnvMode = (typeof env !== 'undefined' && env && typeof env.get === 'function')
  ? env.get('SMARTLOCK_DEVICE')
  : undefined;
const defaultMode = rawEnvMode === 'real' ? 'real' : 'wokwi';
let s = flow.get('sl23_dashboard_state') || {
  deviceMode:defaultMode,
  online:false, availability:'UNKNOWN', lastHeartbeatTs:null,
  door:'UNKNOWN', servoTarget:null, servoMeasured:'NOT_MEASURED',
  bolt:'UNKNOWN', pending:null, lastResult:'Đang khởi tạo',
  lastRoundtrip:null, updatedAt:null, logs:[]
};
const mode = (s.deviceMode === 'real' || s.deviceMode === 'wokwi') ? s.deviceMode : defaultMode;
s.deviceMode = mode;
if (!Array.isArray(s.logs)) s.logs = [];
function log(text) {
  s.logs.unshift({ time:new Date(now).toLocaleTimeString('vi-VN'), message:text });
  s.logs = s.logs.slice(0,30);
}
function asText(v) { return Buffer.isBuffer(v) ? v.toString('utf8') : String(v == null ? '' : v); }
function asObject(v) {
  if (v && typeof v === 'object' && !Buffer.isBuffer(v) && !Array.isArray(v)) return v;
  try {
    const parsed = JSON.parse(asText(v));
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
  } catch(e) { return null; }
}
function mapRealDoorState(v) {
  if (v === 'closed') return 'CLOSED';
  if (v === 'open') return 'OPEN';
  return null;
}
function expirePending(isRealMode) {
  if (s.pending && now - s.pending.sent_at >= TIMEOUT_MS) {
    if (isRealMode) {
      s.lastResult = 'CHƯA NHẬN PHẢN HỒI · ' + s.pending.command + ' · 8 giây';
      log('CHƯA NHẬN PHẢN HỒI ' + s.pending.command + ' (quá 8 giây)');
    } else {
      s.lastResult = 'TIMEOUT · ' + s.pending.command + ' · 8 giây';
      log('TIMEOUT ' + s.pending.command + ' (' + s.pending.request_id + ')');
    }
    s.pending = null;
  }
}
const topic = String(msg.topic || '');
if (mode === 'wokwi') {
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
} else if (topic.startsWith(REAL_PREFIX) && msg.retain !== true) {
  // Đảm bảo lệnh quá 8s hết hạn trước khi xử lý gói đến muộn trước tick kế tiếp.
  expirePending(true);
  if (topic === REAL_PREFIX + 'telemetry') {
    const data = asObject(msg.payload);
    const mappedDoor = data ? mapRealDoorState(data.door_state) : null;
    if (data && data.device_id === REAL_DEVICE_ID && mappedDoor &&
        (data.lock_state === 'locked' || data.lock_state === 'unlocked')) {
      const wasOnline = s.online;
      s.lastHeartbeatTs = now;
      s.availability = 'ONLINE';
      s.online = true;
      s.bolt = 'UNKNOWN';
      s.servoTarget = null;
      s.servoMeasured = 'NOT_MEASURED';
      if (!wasOnline) log('ESP32 thật ONLINE (đã nhận telemetry)');
      const changed = s.door !== mappedDoor;
      s.door = mappedDoor;
      if (changed) log('Cửa: ' + (s.door === 'OPEN' ? 'MỞ' : 'ĐÓNG'));
      if (s.pending && data.source === 'web_command') {
        const expected = s.pending.command === 'LOCK' ? 'locked' : 'unlocked';
        if (data.lock_state === expected) {
          const elapsed = now - s.pending.sent_at;
          if (elapsed >= 0 && elapsed < TIMEOUT_MS) {
            s.lastRoundtrip = elapsed;
            s.lastResult = (data.lock_state === 'locked' ? 'ESP32 báo ĐÃ KHÓA' : 'ESP32 báo ĐÃ MỞ KHÓA') + ' · ' + elapsed + ' ms';
            s.pending = null;
            log('Quan sát telemetry: ' + s.lastResult);
          }
        }
      }
    }
  } else if (topic === REAL_PREFIX + 'event' || topic === REAL_PREFIX + 'events') {
    const data = asObject(msg.payload);
    if (data && data.device_id === REAL_DEVICE_ID &&
        typeof data.event === 'string' && data.event.trim()) {
      const evt = data.event.trim();
      const mappedDoor = mapRealDoorState(data.door_state);
      if (mappedDoor) {
        const changed = s.door !== mappedDoor;
        s.door = mappedDoor;
        if (changed) log('Cửa: ' + (s.door === 'OPEN' ? 'MỞ' : 'ĐÓNG'));
      }
      const isMatchedReject = !!(s.pending &&
        data.source === 'web_command' &&
        ((s.pending.command === 'LOCK' && evt === 'lock_rejected_door_open') ||
         (s.pending.command === 'UNLOCK' && evt === 'unlock_rejected_door_open')));
      if (isMatchedReject) {
        if (!mappedDoor) s.door = 'OPEN';
        s.lastResult = 'TỪ CHỐI · ' + s.pending.command + ' (' + evt + ')';
        log(s.lastResult);
        s.pending = null;
      } else {
        log('Sự kiện (' + evt + ')' + (data.source ? ' [' + data.source + ']' : ''));
      }
    }
  }
}
// Tick chạy 1 giây một lần, ngăn bỏ sót timeout và mất heartbeat.
expirePending(mode === 'real');
if (s.online && Number.isFinite(s.lastHeartbeatTs) &&
    now - s.lastHeartbeatTs >= HEARTBEAT_TIMEOUT_MS) {
  s.online = false;
  s.availability = 'OFFLINE';
  s.door = 'UNKNOWN';
  s.servoTarget = null;
  log(mode === 'real'
    ? 'ESP32 thật OFFLINE (Watchdog: mất telemetry 60 giây)'
    : 'ESP32 OFFLINE (Watchdog: mất ALIVE 60 giây)');
}
s.updatedAt = new Date(now).toISOString();
flow.set('sl23_dashboard_state', s);
return { payload: { kind:'snapshot', state:s } };
