// Test logic Node-RED Function in isolation. No network or device needed.
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const nodes = JSON.parse(fs.readFileSync(path.join(__dirname,'../node-red/SmartLock_Dashboard2_Local.json'),'utf8'));
const fn = label => {
  const src = nodes.find(n=>n.type==='function' && n.name===label)?.func;
  assert(src, `Missing function: ${label}`);
  return new Function('msg','flow','node','Buffer','Date', src);
};
const init = fn('Khởi tạo trạng thái (Local)');
const guard = fn('WEB → Kiểm tra lệnh + request_id');
const telemetry = fn('MQTT + ACK + Watchdog + Timeout');
const memory = new Map();
const clock = {now:1700000000000};
class ClockDate extends Date {
  constructor(...args) { super(...(args.length ? args : [clock.now])); }
  static now(){return clock.now;}
}
let warnings=[];
const node = {warn:s=>warnings.push(s),status:()=>{}};
const flow = { get:k=>memory.get(k), set:(k,v)=>memory.set(k,v) };
const exec=(f,msg)=>f(msg,flow,node,Buffer,ClockDate);
const prefix='smartlock/group23/duong2026/demo/';
function send(topic,payload){ return exec(telemetry,{topic:prefix+topic,payload}); }
function state(){return memory.get('sl23_dashboard_state');}
exec(init,{payload:'init'});
assert(!state().online,'initial state should be offline');
assert.strictEqual(exec(guard,{payload:{action:'command',command:'UNLOCK'}})[0],null,'offline command should be blocked');
send('heartbeat','ALIVE');
assert(state().online);
send('lock_state',{type:'lock_state',source:'esp32',door_state:'CLOSED',servo_target_angle:0,servo_position:'NOT_MEASURED',bolt_state:'UNKNOWN'});
assert.strictEqual(state().door,'CLOSED');
let req=exec(guard,{payload:{action:'command',command:'LOCK'}})[0];
assert(req && req.topic===prefix+'cmd');
let msg=JSON.parse(req.payload);
assert.strictEqual(msg.source,'node-red');
assert.strictEqual(msg.command,'LOCK');
clock.now += 950;
send('status',{type:'ack',source:'esp32',status:'ACCEPTED',command:'LOCK',request_id:msg.request_id,servo_target_angle:0});
assert(!state().pending);
assert(state().lastResult.includes('ACK_MATCHED'));
// bad/duplicate ACKs must not mark success
let previous=state().lastResult;
send('status',{type:'ack',source:'esp32',status:'ACCEPTED',command:'LOCK',request_id:msg.request_id,servo_target_angle:0});
assert.strictEqual(state().lastResult,previous);
// late ACK
req=exec(guard,{payload:{action:'command',command:'UNLOCK'}})[0];
msg=JSON.parse(req.payload);
clock.now+=8100;
send('status',{type:'ack',source:'esp32',status:'ACCEPTED',command:'UNLOCK',request_id:msg.request_id,servo_target_angle:90});
assert(state().lastResult.includes('TIMEOUT'));
assert(!state().pending);
// heartbeat watchdog
clock.now+=60001;
exec(telemetry,{topic:'__tick',payload:clock.now});
assert(!state().online);
assert.strictEqual(state().door,'UNKNOWN');
console.log('PASS: offline guard, heartbeat, Reed, command JSON, ACK matched, duplicate reject, late timeout, watchdog');
console.log('Dashboard nodes:',nodes.length);
