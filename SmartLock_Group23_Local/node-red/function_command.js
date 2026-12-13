const PREFIX = "smartlock/group23/duong2026/demo/";
const REAL_COMMAND_TOPIC = "smartlock/hoc_duong/esp32_door_01/command";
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
const rawEnvMode = (typeof env !== 'undefined' && env && typeof env.get === 'function')
  ? env.get('SMARTLOCK_DEVICE')
  : undefined;
const deviceMode = (s.deviceMode === 'real' || s.deviceMode === 'wokwi')
  ? s.deviceMode
  : (rawEnvMode === 'real' ? 'real' : 'wokwi');
s.deviceMode = deviceMode;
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
const isFaceOrigin = msg.smartlockOrigin === 'face';
if (isFaceOrigin && (deviceMode !== 'real' || body.command !== 'UNLOCK')) {
  return reject(deviceMode !== 'real'
    ? 'W12 Face AI bị từ chối: chỉ hỗ trợ UNLOCK ở chế độ ESP32 thật (real)'
    : 'W12 Face AI bị từ chối: chỉ cho phép đề xuất lệnh UNLOCK');
}
if (!s.online || !Number.isFinite(s.lastHeartbeatTs) ||
    now - s.lastHeartbeatTs >= HEARTBEAT_TIMEOUT_MS) {
  const reason = deviceMode === 'real'
    ? 'Không gửi lệnh: ESP32 thật chưa có telemetry mới'
    : 'Không gửi lệnh: ESP32 chưa có heartbeat mới';
  return reject(isFaceOrigin ? 'W12 Face AI · ' + reason : reason);
}
if (s.pending) {
  const reason = deviceMode === 'real'
    ? 'Đang chờ phản hồi lệnh trước, không gửi lệnh chồng'
    : 'Đang chờ ACK, không gửi lệnh chồng';
  return reject(isFaceOrigin ? 'W12 Face AI · ' + reason : reason);
}
if (deviceMode === 'real') {
  // ESP32 thật yêu cầu Reed CLOSED cho cả LOCK và UNLOCK.
  if (s.door !== 'CLOSED') {
    const reason = 'Không ' + body.command + ': Reed chưa xác nhận cửa CLOSED';
    return reject(isFaceOrigin ? 'W12 Face AI · ' + reason : reason);
  }
  const action = body.command === 'LOCK' ? 'lock' : 'unlock';
  s.pending = {command:body.command,action:action,sent_at:now,mode:'real'};
  s.lastResult = (isFaceOrigin ? 'W12 Face AI · Đang chờ phản hồi: ' : 'Đang chờ phản hồi: ') + body.command;
  log(isFaceOrigin
    ? 'W12 Face AI đề xuất ' + body.command + ' (' + action + ')'
    : 'Web yêu cầu ' + body.command + ' (' + action + ')');
  flow.set('sl23_dashboard_state',s);
  const outgoing = {
    topic: REAL_COMMAND_TOPIC,
    qos: 0, retain: false,
    payload: JSON.stringify({action:action})
  };
  return [outgoing, {payload:{kind:'snapshot',state:s}}];
}
// Không cho cài chốt khi Reed chưa xác nhận cửa đóng.
if (body.command === 'LOCK' && s.door !== 'CLOSED') {
  return reject('Không LOCK: Reed chưa xác nhận cửa CLOSED');
}
const id = 'web-' + now + '-' + Math.random().toString(36).slice(2,8);
s.pending = {command:body.command,request_id:id,sent_at:now};
s.lastResult = 'Đang chờ ACK: ' + body.command;
log('Web yêu cầu ' + body.command + ' (' + id + ')');
flow.set('sl23_dashboard_state',s);
const outgoing = {
  topic: PREFIX + 'cmd',
  qos: 0, retain: false,
  payload: JSON.stringify({command:body.command,request_id:id,source:'node-red'})
};
return [outgoing, {payload:{kind:'snapshot',state:s}}];
