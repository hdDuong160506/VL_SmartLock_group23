const COMMAND_TOPIC = "smartlock/hoc_duong/esp32_door_01/command";
const HEARTBEAT_TIMEOUT_MS = 60000;
const now = Date.now();
let s = flow.get('sl23_dashboard_state');
if (!s) {
  node.warn('Chưa khởi tạo trạng thái Dashboard');
  return null;
}
const body = msg.payload;
if (!body || body.action !== 'command' ||
    !['LOCK','UNLOCK'].includes(body.command)) return null;
if (!Array.isArray(s.logs)) s.logs = [];
function log(text) {
  s.logs.unshift({time:new Date(now).toLocaleTimeString('vi-VN'),message:text});
  s.logs = s.logs.slice(0,30);
}
function reject(reason) {
  s.lastResult = reason;
  log(reason);
  flow.set('sl23_dashboard_state', s);
  return [null, {payload:{kind:'snapshot',state:s}}];
}
if (!s.online || !Number.isFinite(s.lastHeartbeatTs) ||
    now - s.lastHeartbeatTs >= HEARTBEAT_TIMEOUT_MS) {
  return reject('Không gửi lệnh: ESP32 thật chưa có telemetry mới');
}
if (s.pending) {
  return reject('Đang chờ phản hồi lệnh trước, không gửi lệnh chồng');
}
// ESP32 thật yêu cầu Reed CLOSED cho cả LOCK và UNLOCK.
if (s.door !== 'CLOSED') {
  return reject('Không ' + body.command + ': Reed chưa xác nhận cửa CLOSED');
}
const action = body.command === 'LOCK' ? 'lock' : 'unlock';
s.pending = {command:body.command,action:action,sent_at:now};
s.lastResult = 'Đang chờ phản hồi: ' + body.command;
log('Web yêu cầu ' + body.command + ' (' + action + ')');
flow.set('sl23_dashboard_state',s);
const outgoing = {
  topic: COMMAND_TOPIC,
  qos: 0, retain: false,
  payload: JSON.stringify({action:action})
};
return [outgoing, {payload:{kind:'snapshot',state:s}}];
