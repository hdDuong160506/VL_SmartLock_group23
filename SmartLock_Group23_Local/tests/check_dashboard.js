
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root=process.argv[2]||process.cwd();
const body = file => fs.readFileSync(path.join(root,'node-red',file),'utf8');
const wrap=file=>new Function('msg','flow','context','node','Buffer','Date','env',body(file));
const init=wrap('function_init.js');
const guard=wrap('function_command.js');
const receive=wrap('function_telemetry.js');
const policy=wrap('function_face_unlock.js');
let now=1700000000000;
class Clock extends Date {
    constructor(...args) {super(...(args.length ? args : [now]));}
    static now(){return now;}
}
const memory=new Map(), contexts=new Map(), variables=new Map();
variables.set('SMARTLOCK_FACE_ALLOWED_IDS','user01');
variables.set('SMARTLOCK_FACE_CAMERA_ID','ov3660');
variables.set('SMARTLOCK_FACE_TRUSTED_TOPIC','smartlock/group23/private/face_event');
variables.set('SMARTLOCK_FACE_AUTO_UNLOCK',false);
variables.set('SMARTLOCK_FACE_REQUIRE_SCAN',true);
const mapAPI=m=>({get:k=>m.get(k),set:(k,v)=>m.set(k,v)});
const node={warn(){},status(){},error(){}};
function run(func,msg){
    if(!contexts.has(func))contexts.set(func,new Map());
    return func(msg,mapAPI(memory),mapAPI(contexts.get(func)),node,Buffer,Clock,mapAPI(variables));
}
const prefix='smartlock/hoc_duong/esp32_door_01/';
const device='esp32_door_01';
const session='0123456789abcdef0123456789abcdef';
const other='fedcba9876543210fedcba9876543210';
const state=()=>memory.get('sl23_dashboard_state');
const scanPayload=()=>({action:'command',command:'UNLOCK'});
const request=(source='web',command='UNLOCK',extras={})=>run(guard,{payload:{action:'command',command},smartlockOrigin:source,...extras})?.[0];
const send=(type,payload,extras={})=>run(receive,{topic:prefix+type,payload,...extras});
const avail=(id,online,extras={})=>send('availability',{v:1,device_id:device,session_id:id,online},extras);
const telemetry=(id,uptime,door='closed',extras={})=>send('telemetry',{v:1,device_id:device,session_id:id,uptime_ms:uptime,uptime_sec:Math.floor(uptime/1000),door_state:door,lock_state:'locked',actuator_target:'locked',source:'heartbeat'},extras);
const ack=(command,extras={})=>send('ack',{
    ...command,device_id:device,uptime_ms:command.issued_uptime_ms+10,status:'EXECUTED',reason:'ok',
    door_state:'closed',lock_state:command.command==='LOCK'?'locked':'unlocked',
    actuator_target:command.command==='LOCK'?'locked':'unlocked',...extras
});
function decode(output){
    assert.ok(output,'expected one command');
    assert.equal(output.topic,prefix+'command');
    assert.ok(output.retain===false);
    const req=typeof output.payload==='string'?JSON.parse(output.payload):output.payload;
    assert.match(req.request_id,/^[0-9a-f]{24,32}$/);
    assert.equal(req.v,1);
    assert.equal(req.expires_uptime_ms-req.issued_uptime_ms,8000);
    return req;
}
function setup() {
    contexts.clear();memory.clear();now=1700000000000;
    variables.set('SMARTLOCK_FACE_AUTO_UNLOCK',false);
    run(init,{});
}
setup();
assert.equal(state().online,false);
assert.ok(!request());
assert.ok(!request('unknown'));
avail(session,true,{retain:true});
assert.ok(!request(),'retained availability cannot authorize');
telemetry(session,10000,'closed',{retain:true});
assert.ok(!request(),'retained telemetry cannot authorize');
telemetry(other,10000);
assert.ok(!request(),'wrong session telemetry cannot authorize');
telemetry(session,10000,'open');
assert.ok(!request(),'Reed OPEN blocks unlock');
assert.ok(!request('web','LOCK'),'Reed OPEN blocks lock');
now+=100;
telemetry(session,10100);
const cmd=decode(request());
assert.equal(cmd.source,'web');
assert.equal(cmd.session_id,session);
assert.ok(!request(),'cannot overlap pending requests');
now+=100;
telemetry(session,10200);
assert.equal(state().pending.request_id,cmd.request_id,'telemetry cannot stand in for ACK');
ack(cmd,{request_id:'a'.repeat(24)});
ack(cmd,{source:'rfid'});
ack(cmd,{session_id:other});
assert.equal(state().pending.request_id,cmd.request_id);
const result=ack(cmd);
assert.ok(!state().pending,'matched execution ACK clears pending');
assert.equal(state().lastAck.request_id,cmd.request_id);
assert.equal(result?.[1]?.payload?.event,'command_executed');
assert.ok(!ack(cmd)?.[1],'duplicate ACK cannot emit audit twice');
now+=900;
const timed=decode(request('web','LOCK'));
now+=8001;
run(receive,{topic:'__tick'});
assert.ok(!state().pending,'tick closes timed-out command');
assert.ok(!ack(timed)?.[1],'late ACK cannot re-settle a timed-out command');
now+=36000;
telemetry(session,10200);
run(receive,{topic:'__tick'});
assert.equal(state().online,false,'duplicate heartbeat does not prolong availability');
assert.ok(!request());
setup();
avail(session,true);
telemetry(session,20000);
const validRfid={eventId:'a'.repeat(24),sessionId:session,scanUptimeMs:19900};
assert.ok(!request('rfid','UNLOCK',{rfid:{...validRfid,scanUptimeMs:9000}}),'stale auth');
assert.ok(!request('rfid','UNLOCK',{rfid:{...validRfid,sessionId:other}}),'wrong-session auth');
const rfid=decode(request('rfid','UNLOCK',{rfid:validRfid}));
assert.equal(rfid.source,'rfid');
ack(rfid);
now+=1000;
assert.ok(!request('rfid','UNLOCK',{rfid:validRfid}),'same RFID scan cannot reissue movement');
const deny=decode(request('rfid','DENY',{rfid:{...validRfid,eventId:'c'.repeat(24)}}));
assert.equal(deny.command,'DENY');
ack(deny);
now+=1000;
const outstanding=decode(request());
avail(other,true);
assert.ok(!state().pending,'new connection invalidates pending command');
assert.ok(!ack(outstanding)?.[1]);
assert.ok(!request(),'new connection needs fresh telemetry');
telemetry(other,50000);
avail(session,false);
assert.equal(state().online,true,'an old connection LWT cannot mark a newer session offline');
avail(other,false);
assert.equal(state().online,false,'current-session LWT must still block commands');

setup();
avail(session,true);
telemetry(session,30000);
const scan='e'.repeat(24);
const facePayload={type:'face_event',source:'esp32_camera',camera_id:'ov3660',scan_id:scan,session_id:'be5d121aa39d4bb099f667042dcbeb5f',frame_seq:0,face_count:1,result:'RECOGNIZED',person_id:'user01',distance:42,threshold:65,door_action:'NONE'};
const evalFace=extras=>run(policy,{topic:'smartlock/group23/private/face_event',payload:{...facePayload,timestamp:new Date(now).toISOString(),...extras}});
assert.ok(!request('face','UNLOCK'),'face gate needs a valid active intent');
for(let i=1;i<4;i++)assert.ok(!evalFace({frame_seq:i}),'Face auto unlock defaults off');
variables.set('SMARTLOCK_FACE_AUTO_UNLOCK',true);
memory.set('sl23_active_face_scan',{scanId:scan,expiresAt:now+12000});
for(let i=4;i<7;i++)assert.ok(!evalFace({frame_seq:i,person_id:'user99'}),'identity not present in allowlist');
for(let i=7;i<9;i++)assert.ok(!evalFace({frame_seq:i}),'needs three consecutive stable frames');
const faceIntent=evalFace({frame_seq:9});
assert.ok(faceIntent);
const face=decode(run(guard,faceIntent)?.[0]);
assert.equal(face.source,'face');
assert.equal(face.command,'UNLOCK');
assert.ok(!evalFace({frame_seq:10}),'one unlock intent per face scan');

setup();
avail(session,true);
telemetry(session,30000);
variables.set('SMARTLOCK_FACE_AUTO_UNLOCK',true);
memory.set('sl23_active_face_scan',{scanId:scan,expiresAt:now+12000});
const rejectedFrames=[
    {result:'UNKNOWN',face_count:1,distance:91,person_id:null},
    {result:'NO_FACE',face_count:0,distance:null,person_id:null},
    {result:'MULTIPLE_FACES',face_count:2,distance:null,person_id:null},
    {result:'ERROR',face_count:0,distance:null,person_id:null}
];
for(const [idx,payload] of rejectedFrames.entries()){
    assert.ok(!evalFace({...payload,frame_seq:idx+1}),'failed or ambiguous face recognition cannot request unlock');
}
assert.ok(!run(policy,{topic:'smartlock/group23/private/face_event',payload:{...facePayload,frame_seq:9,timestamp:new Date(now-120000).toISOString()}}),'old face event must be ignored');
memory.set('sl23_active_face_scan',{scanId:scan,expiresAt:now-1});
for(const seq of [10,11,12])assert.ok(!evalFace({frame_seq:seq}),'expired scan blocks recognition intents');

console.log('PASS: real-only shared WEB/RFID/Face gate; nonretained freshness, Reed, ACK correlation, timeout, dedup and new session');
