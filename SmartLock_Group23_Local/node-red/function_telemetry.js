const TOPIC_PREFIX = "smartlock/hoc_duong/esp32_door_01/";
const DEVICE_ID = "esp32_door_01";
const TIMEOUT_MS = 8000;
const HEARTBEAT_TIMEOUT_MS = 60000;
const now = Date.now();
let s = flow.get('sl23_dashboard_state') || {
  online:false, availability:'UNKNOWN', lastHeartbeatTs:null,
  door:'UNKNOWN', servoTarget:null, servoMeasured:'NOT_MEASURED',
  bolt:'UNKNOWN', pending:null, lastResult:'Đang khởi tạo',
  lastRoundtrip:null, updatedAt:null, logs:[]
};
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
function mapDoorState(v) {
  if (v === 'closed') return 'CLOSED';
  if (v === 'open') return 'OPEN';
  return null;
}
function expirePending() {
  if (s.pending && now - s.pending.sent_at >= TIMEOUT_MS) {
    s.lastResult = 'CHƯA NHẬN PHẢN HỒI · ' + s.pending.command + ' · 8 giây';
    log('CHƯA NHẬN PHẢN HỒI ' + s.pending.command + ' (quá 8 giây)');
    s.pending = null;
  }
}
const topic = String(msg.topic || '');
if (topic.startsWith(TOPIC_PREFIX) && msg.retain !== true) {
  // Đảm bảo lệnh quá 8s hết hạn trước khi xử lý gói đến muộn trước tick kế tiếp.
  expirePending();
  if (topic === TOPIC_PREFIX + 'telemetry') {
    const data = asObject(msg.payload);
    const mappedDoor = data ? mapDoorState(data.door_state) : null;
    if (data && data.device_id === DEVICE_ID && mappedDoor &&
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
  } else if (topic === TOPIC_PREFIX + 'event' || topic === TOPIC_PREFIX + 'events') {
    const data = asObject(msg.payload);
    if (data && data.device_id === DEVICE_ID &&
        typeof data.event === 'string' && data.event.trim()) {
      const evt = data.event.trim();
      const mappedDoor = mapDoorState(data.door_state);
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
// Tick chạy 1 giây một lần, ngăn bỏ sót timeout và mất telemetry.
expirePending();
if (s.online && Number.isFinite(s.lastHeartbeatTs) &&
    now - s.lastHeartbeatTs >= HEARTBEAT_TIMEOUT_MS) {
  s.online = false;
  s.availability = 'OFFLINE';
  s.door = 'UNKNOWN';
  s.servoTarget = null;
  log('ESP32 thật OFFLINE (Watchdog: mất telemetry 60 giây)');
}
s.updatedAt = new Date(now).toISOString();
flow.set('sl23_dashboard_state', s);
return { payload: { kind:'snapshot', state:s } };
