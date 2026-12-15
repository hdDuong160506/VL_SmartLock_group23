// Email body contains ONLY trusted, normalized fields from gate function.
if (!msg || msg.topic !== '__smartlock_alert_ready' || !msg.payload || typeof msg.payload !== 'object') return null;
const recipient=String(env.get('SMARTLOCK_EMAIL_TO') || '').trim();
// One recipient only, no commas/semicolons/newlines to avoid accidental wide forwarding.
if (recipient.length > 254 || !/^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/.test(recipient)) {
  node.warn('SMARTLOCK_EMAIL_TO is unset or invalid; no email sent');
  return null;
}
const e=msg.payload;
const asText=v=>typeof v==='string'&&v ? v : 'Không có';
const occurred=new Date(Number(e.observed_at) || Date.now());
const clock=occurred.toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh',hour12:false});
const sev=e.severity==='critical' ? 'KHẨN CẤP' : 'CẢNH BÁO';
const label=({
  forced_entry:'Cửa bị mở bất thường',tamper_vibration:'Phát hiện rung bất thường',
  rfid_denied_offline:'RFID bị từ chối khi mất kết nối',rfid_denied:'RFID bị từ chối',
  access_denied:'Truy cập bị từ chối',lock_rejected_door_open:'Không cho khóa khi cửa mở',
  unlock_rejected_door_open:'Không cho mở khóa khi cửa mở',
  face_unknown_repeated:'Nhận diện khuôn mặt UNKNOWN liên tiếp',
  telemetry_timeout:'Không nhận telemetry từ ESP32 hơn 120 giây'
})[e.event_type] || 'Bất thường tại cửa';
const lines=[
  'HỆ THỐNG SMART LOCK – NHÓM 23',
  '',
  'Mức độ: '+sev,
  'Sự kiện: '+label,
  'Mã sự kiện: '+asText(e.event_type),
  'Thời điểm Node-RED tiếp nhận: '+clock+' (giờ Việt Nam)',
  'Thiết bị: '+asText(e.device_id),
  'Nguồn: '+asText(e.source),
  'Cửa: '+asText(e.door_state),
  'Khóa: '+asText(e.lock_state),
  'UID: '+asText(e.uid),
  'Chi tiết: '+asText(e.detail),
  'Sự kiện gửi bù sau mất MQTT: '+(e.buffered?'Có':'Không'),
  'Uptime ESP32 lúc tạo sự kiện: '+(e.event_uptime_sec===null?'Không có':e.event_uptime_sec+' giây'),
  '',
  'Vui lòng kiểm tra trạng thái thực tế và camera nếu cần.',
  'Đây là cảnh báo tự động. Email không xác nhận chốt vật lý đã khóa hay mở.'
];
msg.to=recipient;
msg.topic='[SmartLock23]['+sev+'] '+label;
msg.payload=lines.join('\n');
msg._smartlock_event_type=e.event_type;
return msg;
