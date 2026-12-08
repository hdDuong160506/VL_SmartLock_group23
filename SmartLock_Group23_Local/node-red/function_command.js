const PREFIX = "smartlock/group23/duong2026/demo/";
const now = Date.now();
let s = flow.get('sl23_dashboard_state');
if (!s) {
  node.warn('Chưa khởi tạo trạng thái Dashboard');
  return null;
}
const body = msg.payload;
if (!body || body.action !== 'command' ||
    !['LOCK','UNLOCK'].includes(body.command)) return null;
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
    now - s.lastHeartbeatTs > 60000) {
  return reject('Không gửi lệnh: ESP32 chưa có heartbeat mới');
}
if (s.pending) return reject('Đang chờ ACK, không gửi lệnh chồng');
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
