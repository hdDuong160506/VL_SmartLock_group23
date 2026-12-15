// Monitor real ESP32: only alert after at least one FRESH telemetry packet was seen.
const REAL_TOPIC='smartlock/hoc_duong/esp32_door_01/telemetry';
const DEVICE='esp32_door_01';
const TIMEOUT_MS=120000;
const now=Date.now();
let s=context.get('monitor') || {seen:false,lastSeen:0,offlineRaised:false};
if (msg && msg.topic === REAL_TOPIC) {
  if (msg.retain === true || msg.retain === 'true' || msg.retain === 1) return null;
  let p=msg.payload;
  if (typeof p === 'string') {try{p=JSON.parse(p);}catch(e){return null;}}
  if (!p || typeof p !== 'object' || Array.isArray(p) || p.device_id !== DEVICE ||
    !['open','closed'].includes(p.door_state) || !['locked','unlocked'].includes(p.lock_state)) return null;
  s.seen=true;
  s.lastSeen=now;
  s.offlineRaised=false;
  context.set('monitor',s);
  return null;
}
if (!msg || msg.topic !== '__smartlock_monitor_tick') return null;
if (s.seen && !s.offlineRaised && now-s.lastSeen >= TIMEOUT_MS) {
  s.offlineRaised=true;
  context.set('monitor',s);
  return {topic:'__smartlock_alert_offline',_smartlock_internal_alert:true,
    payload:{device_id:DEVICE,event:'telemetry_timeout'}};
}
return null;
