// Smart Lock Group 23 — MQTT -> Supabase input gate.
// All authentication is server-side. Never put the Supabase key in ui-template.
const TOPIC_EVENTS = 'smartlock/hoc_duong/esp32_door_01/events';
const TOPIC_FACE = 'smartlock/group23/private/face_event';
const DEVICE_ID = 'esp32_door_01';
const ALLOWED_EVENTS = new Set([
  'rfid_scan','rfid_offline_fallback','rfid_denied_offline',
  'lock_rejected_door_open','unlock_rejected_door_open',
  'tamper_vibration','forced_entry','access_denied','rfid_authorized',
  'door_changed','system_error',
  'command_executed','command_rejected'
]);
const CRITICAL = new Set(['tamper_vibration','forced_entry']);
const UID_RE = /^(?:[0-9A-F]{8}|[0-9A-F]{14}|[0-9A-F]{20})$/;
const SESSION_HEX_RE = /^[0-9a-f]{32}$/;
const RFID_EVENT_ID_RE = /^([0-9a-f]{32})-([0-9]{1,20})$/;
const FACE_SESSION_RE = /^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$/;
const FACE_MAX_SKEW_MS = 15000;
const RFID_UID_COOLDOWN_MS = 4000;
const RFID_UID_CACHE_TTL_MS = 60000;
const RFID_EVENT_CACHE_TTL_MS = 600000;
const FACE_CACHE_TTL_MS = 600000;
const CAPTURE_CACHE_TTL_MS = 600000;
const MAX_CACHE_ENTRIES = 256;

function enabled(name) { const x=env.get(name); return x===true || x==='true'; }
function hasOwn(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }
function asObject(v) {
  try {
    if (typeof Buffer !== 'undefined' && Buffer.isBuffer(v)) {
      if (v.length > 4096) return null;
      return JSON.parse(v.toString('utf8'));
    }
    if (typeof v === 'string') {
      if (v.length > 4096) return null;
      return JSON.parse(v);
    }
    return v;
  } catch(e) { return null; }
}
function norm(v, max) { return typeof v==='string' ? v.slice(0,max) : ''; }
function hash64(s) {
  // Two independent FNV-1a 32-bit passes. Firmware-provided event_id is preferred.
  function fnv(seed, input) {let h=seed>>>0;for(let i=0;i<input.length;i++){h^=input.charCodeAt(i);h=Math.imul(h,16777619)>>>0;}return h.toString(16).padStart(8,'0');}
  return fnv(2166136261,s)+fnv(3819177461,s);
}
function pruneCache(map, now, maxAgeMs, maxEntries) {
  for (const k of Object.keys(map)) {
    const v = map[k];
    const ts = typeof v === 'number' ? v : (v && typeof v.ts === 'number' ? v.ts : -1);
    if (!Number.isFinite(ts) || ts < 0 || now - ts > maxAgeMs || ts > now + 60000) delete map[k];
  }
  const keys = Object.keys(map);
  if (keys.length > maxEntries) {
    keys.sort((a, b) => {
      const ta = typeof map[a] === 'number' ? map[a] : map[a].ts;
      const tb = typeof map[b] === 'number' ? map[b] : map[b].ts;
      return ta - tb;
    });
    for (let i = 0; i < keys.length - maxEntries; i++) delete map[keys[i]];
  }
}

if (!enabled('SMARTLOCK_SUPABASE_ENABLED')) return null;
const topic = String(msg.topic || '');
if (msg.retain===true || msg.retain==='true' || msg.retain===1) return null;
if (topic!==TOPIC_EVENTS && topic!==TOPIC_FACE) return null;
const raw=asObject(msg.payload);
if (!raw || typeof raw!=='object' || Array.isArray(raw)) return null;
const now=Date.now();
let record=null, rfidMeta=null, shouldLookup=false, shouldCapture=false;

if(topic===TOPIC_EVENTS) {
  if(raw.device_id!==DEVICE_ID || !ALLOWED_EVENTS.has(raw.event)) return null;
  const event_type=raw.event;
  const uptimeMs=(Number.isSafeInteger(raw.uptime_ms)&&raw.uptime_ms>=0)?raw.uptime_ms:null;
  const uptime=Number.isSafeInteger(raw.event_uptime_sec)&&raw.event_uptime_sec>=0
    ? raw.event_uptime_sec
    : (uptimeMs!==null ? Math.floor(uptimeMs/1000) : null);
  if(raw.uid!==undefined && raw.uid!==null && typeof raw.uid!=='string') return null;
  const rawUid=typeof raw.uid==='string' ? raw.uid : '';
  const uid=rawUid.toUpperCase();
  if(uid && !UID_RE.test(uid)) return null;
  const strictUppercaseUid=(rawUid.length>0 && rawUid===uid && UID_RE.test(rawUid));
  const rawDoor=norm(raw.door_state,16).toLowerCase();
  const door=['open','closed'].includes(rawDoor)?rawDoor:null;
  const rawLock=norm(raw.lock_state,16).toLowerCase();
  const lock=['locked','unlocked'].includes(rawLock)?rawLock:null;
  const source=norm(raw.source,48);
  const detail=norm(raw.detail,200);
  const bufferFlag=raw.buffered===true;
  const rawEventId=typeof raw.event_id==='string' ? raw.event_id : '';
  const idSeed=JSON.stringify([DEVICE_ID,event_type,uptime,uid,source,detail,door,lock,Math.floor(now/60000)]);
  const eventKey=(/^[a-zA-Z0-9_-]{8,100}$/.test(rawEventId))
    ? ('evt_'+DEVICE_ID+'_'+rawEventId)
    : ('evt_'+hash64(idSeed));
  record={event_key:eventKey,device_id:DEVICE_ID,event_type,
    severity:CRITICAL.has(event_type)?'critical':event_type.includes('denied')||event_type.includes('rejected')?'warning':'info',
    source,detail,uid:uid||null,person_id:null,door_state:door,lock_state:lock,
    event_uptime_sec:uptime,buffered:bufferFlag,image_path:null};

  if (event_type==='rfid_scan' && enabled('SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED')) {
    const validSession=(typeof raw.session_id==='string' && SESSION_HEX_RE.test(raw.session_id));
    const eventMatch=RFID_EVENT_ID_RE.exec(rawEventId);
    const validEventId=!!(eventMatch && validSession && eventMatch[1]===raw.session_id);
    const validV1Rfid=(raw.v===1 && raw.buffered===false && validSession && validEventId &&
      uptimeMs!==null && strictUppercaseUid);
    if (validV1Rfid) {
      rfidMeta={eventId:rawEventId,sessionId:raw.session_id,scanUptimeMs:uptimeMs};
      const eventSeen=context.get('rfid_event_seen')||{};
      const uidSeen=context.get('rfid_seen')||{};
      pruneCache(eventSeen, now, RFID_EVENT_CACHE_TTL_MS, MAX_CACHE_ENTRIES);
      pruneCache(uidSeen, now, RFID_UID_CACHE_TTL_MS, MAX_CACHE_ENTRIES);
      const isReplayEvent=hasOwn(eventSeen, rawEventId);
      const isUidCooldown=hasOwn(uidSeen, uid) && now>=uidSeen[uid] && (now-uidSeen[uid])<RFID_UID_COOLDOWN_MS;
      eventSeen[rawEventId]=now;
      if (!isReplayEvent && !isUidCooldown) {
        shouldLookup=true;
        uidSeen[uid]=now;
      }
      context.set('rfid_event_seen', eventSeen);
      context.set('rfid_seen', uidSeen);
    }
  }
  if (CRITICAL.has(event_type) && !bufferFlag && enabled('SMARTLOCK_SUPABASE_STORAGE_ENABLED')) {
    const captureSeen=context.get('capture_seen')||{};
    pruneCache(captureSeen, now, CAPTURE_CACHE_TTL_MS, MAX_CACHE_ENTRIES);
    if (!hasOwn(captureSeen, eventKey)) {
      shouldCapture=true;
      captureSeen[eventKey]=now;
      pruneCache(captureSeen, now, CAPTURE_CACHE_TTL_MS, MAX_CACHE_ENTRIES);
    }
    context.set('capture_seen', captureSeen);
  }
} else {
  // Face events: audit only for real ESP32-CAM v1 trusted AI shape; never issue lock actions here.
  if(raw.v!==undefined && raw.v!==1) return null;
  if(raw.type!=='face_event'||raw.source!=='esp32_camera'||raw.camera_id!=='ov3660'||raw.door_action!=='NONE') return null;
  if(!['UNKNOWN','RECOGNIZED'].includes(raw.result)) return null;
  if(typeof raw.session_id!=='string' || !FACE_SESSION_RE.test(raw.session_id)) return null;
  if(!Number.isSafeInteger(raw.frame_seq) || raw.frame_seq<=0) return null;
  const eventMs=(typeof raw.timestamp==='string') ? Date.parse(raw.timestamp) : NaN;
  if(!Number.isFinite(eventMs) || Math.abs(now-eventMs)>FACE_MAX_SKEW_MS) return null;
  if(raw.face_count!==1) return null;
  if(typeof raw.threshold!=='number' || !Number.isFinite(raw.threshold) || raw.threshold<=0) return null;

  let person='';
  if(raw.result==='RECOGNIZED') {
    if(typeof raw.person_id!=='string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(raw.person_id)) return null;
    if(typeof raw.distance!=='number' || !Number.isFinite(raw.distance) || raw.distance<0 || raw.distance>raw.threshold) return null;
    person=raw.person_id;
  } else {
    if(raw.person_id!==null) return null;
    const validUnknownDist=(raw.distance===null) ||
      (typeof raw.distance==='number' && Number.isFinite(raw.distance) && raw.distance>raw.threshold);
    if(!validUnknownDist) return null;
  }

  // Frame-level replay filtering per AI session.
  const seqCache=context.get('face_session_seq')||{};
  pruneCache(seqCache, now, FACE_CACHE_TTL_MS, MAX_CACHE_ENTRIES);
  const prevSeq=hasOwn(seqCache, raw.session_id) ? seqCache[raw.session_id] : null;
  if(prevSeq && raw.frame_seq<=prevSeq.seq) {
    context.set('face_session_seq', seqCache);
    return null;
  }
  seqCache[raw.session_id]={seq:raw.frame_seq,ts:now};
  context.set('face_session_seq', seqCache);

  const name=raw.result==='UNKNOWN'?'face_unknown':'face_recognized';
  // Windowed audit sampling to avoid writing a row for every video frame.
  const bucket=Math.floor(now/(raw.result==='UNKNOWN'?60000:300000));
  const key='face_'+hash64(JSON.stringify(['ov3660',name,person,bucket]));
  record={event_key:key,device_id:DEVICE_ID,event_type:name,
    severity:name==='face_unknown'?'warning':'info',source:'face_ai',
    detail:'Kết quả nhận diện (không lưu ảnh khuôn mặt thô)',
    uid:null,person_id:person||null,door_state:null,lock_state:null,
    event_uptime_sec:null,buffered:false,image_path:null};
  const seen=context.get('face_seen')||{};
  pruneCache(seen, now, FACE_CACHE_TTL_MS, MAX_CACHE_ENTRIES);
  if(hasOwn(seen, key)) {
    context.set('face_seen', seen);
    return null;
  }
  seen[key]=now;
  context.set('face_seen', seen);
}

const log={payload:record,_sb:{record},topic:'__sb_insert'};
const auth=(shouldLookup && rfidMeta)?{payload:null,_sb:{record,rfid:rfidMeta},topic:'__sb_lookup'}:null;
const capture=shouldCapture?{payload:null,_sb:{record},topic:'__sb_capture'}:null;
return [log,auth,capture];
