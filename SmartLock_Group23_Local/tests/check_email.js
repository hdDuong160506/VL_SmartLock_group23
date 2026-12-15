
const assert = require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const root=process.argv[2]||process.cwd();
const build=file=>new Function('msg','env','context','node','Buffer','Date',fs.readFileSync(path.join(root,'node-red',file),'utf8'));
const monitor=build('function_email_monitor.js'),gate=build('function_email_gate.js'),compose=build('function_email_compose.js');
const memory=new Map();
const vars=new Map([['SMARTLOCK_EMAIL_TO','test@example.invalid'],['SMARTLOCK_EMAIL_ENABLED','false']]);
let ts=1700000000000;
class Clock extends Date{static now(){return ts;}}
function run(func,msg){
    if(!memory.has(func))memory.set(func,new Map());
    const m=memory.get(func);
    return func(msg,{get:k=>vars.get(k)},{get:k=>m.get(k),set:(k,v)=>m.set(k,v)},{warn(){}},Buffer,Clock);
}
const fixture={topic:'smartlock/hoc_duong/esp32_door_01/events',payload:{
    v:1,device_id:'esp32_door_01',event:'tamper_vibration',detail:'vibration',source:'sw420_sensor',door_state:'closed',lock_state:'locked'
}};
assert.equal(run(gate,fixture),null);
vars.set('SMARTLOCK_EMAIL_ENABLED','true');
assert.equal(run(gate,{...fixture,retain:true}),null);
const alert=run(gate,fixture);
assert.equal(alert.payload.event_type,'tamper_vibration');
assert.equal(run(gate,fixture),null,'per-event cooldown stops repeats');
const mail=run(compose,structuredClone(alert));
assert.equal(mail.to,'test@example.invalid');
assert.match(mail.payload,/Phát hiện rung bất thường/);
vars.set('SMARTLOCK_EMAIL_TO','test@example.invalid, second@example.invalid');
assert.equal(run(compose,structuredClone(alert)),null,'one recipient only');
const payload={type:'face_event',source:'esp32_camera',camera_id:'ov3660',scan_id:'a'.repeat(24),session_id:'b1a3b9d82c4541589d51657dd83a8907',result:'UNKNOWN',person_id:null,face_count:1,distance:90,threshold:65,door_action:'NONE'};
const face=n=>({topic:'smartlock/group23/private/face_event',payload:{...payload,frame_seq:n,timestamp:new Date(ts).toISOString()}});
assert.equal(run(gate,face(1)),null);
assert.equal(run(gate,face(2)),null);
assert.equal(run(gate,face(3)).payload.event_type,'face_unknown_repeated');
assert.equal(run(gate,face(4)),null,'unknown spam capped');
assert.equal(run(monitor,{topic:'__smartlock_monitor_tick'}),null);
run(monitor,{topic:'smartlock/hoc_duong/esp32_door_01/telemetry',payload:{v:1,session_id:'f'.repeat(32),uptime_ms:100,device_id:'esp32_door_01',door_state:'closed',lock_state:'locked'}});
ts+=120001;
const expired=run(monitor,{topic:'__smartlock_monitor_tick'});
assert.equal(run(gate,expired).payload.event_type,'telemetry_timeout');
assert.equal(run(monitor,{topic:'__smartlock_monitor_tick'}),null);
console.log('PASS: Gmail address/whitelist, validation, alerts, cooldowns and telemetry loss with SMTP isolated');
