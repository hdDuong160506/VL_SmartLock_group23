
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const root=process.argv[2]||process.cwd();
const loader=name=>new Function('msg','env','context','node','Buffer','Date',fs.readFileSync(path.join(root,'supabase/functions',name+'.js'),'utf8'));
const vars=new Map(Object.entries({
    SMARTLOCK_SUPABASE_ENABLED:'true',SMARTLOCK_SUPABASE_URL:'https://dummytest123.supabase.co',
    SMARTLOCK_SUPABASE_SECRET_KEY:'sb_'+'secret_'+'fixtureOnly123456',SMARTLOCK_SUPABASE_RFID_LOOKUP_ENABLED:'true',
    SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED:'false',SMARTLOCK_SUPABASE_STORAGE_ENABLED:'true',
    SMARTLOCK_CAMERA_CAPTURE_URL:'http://192.168.100.2/capture'
}));
const caches=new Map();
const node={warn(){},status(){},error(){}};
let now=1700000000000;
class Clock extends Date{static now(){return now;}}
const run=(name,msg)=>{
    if(!caches.has(name))caches.set(name,new Map());
    const mem=caches.get(name);
    return loader(name)(msg,{get:key=>vars.get(key)},{get:key=>mem.get(key),set:(key,value)=>mem.set(key,value)},node,Buffer,Clock);
};
const device='esp32_door_01';
const mqtt='smartlock/hoc_duong/esp32_door_01/events';
const session='0'.repeat(32);
const eventId=session+'-000001';
const complete={v:1,device_id:device,event:'rfid_scan',source:'rfid_reader',detail:'fixture',uid:'21ABCDEF',door_state:'closed',lock_state:'locked',event_uptime_sec:10,uptime_ms:10000,buffered:false,event_id:eventId,session_id:session};
assert.ok(!run('normalize',{topic:mqtt,payload:complete,retain:true}));
assert.ok(!run('normalize',{topic:mqtt,payload:{...complete,device_id:'different'}}));
assert.ok(!run('normalize',{topic:mqtt,payload:{...complete,uid:'not-a-card'}}));
let malformedIndex=0;
for(const invalid of [{v:null},{uid:'2'},{buffered:true},{session_id:'wrong'},{uptime_ms:-1},{event_id:'x'}]){
    malformedIndex++;
    assert.ok(!run('normalize',{topic:mqtt,payload:{...complete,event_id:session+'-'+String(malformedIndex+10).padStart(6,'0'),...invalid}})?.[1],'malformed RFID must not reach lookup');
}
const actions=run('normalize',{topic:mqtt,payload:complete});
assert.ok(actions?.[0]&&actions?.[1]);
assert.deepEqual(actions[1]._sb.rfid,{eventId,sessionId:session,scanUptimeMs:10000});
assert.ok(!run('normalize',{topic:mqtt,payload:complete})?.[1],'same reader scan does not repeat lookup');
assert.match(run('prepare_lookup',actions[1]).url,/uid=eq\.21ABCDEF/);
const fromDB={...actions[1],statusCode:200,payload:[{uid:complete.uid,enabled:true}]};
assert.ok(!run('lookup_result',fromDB)?.[0],'RFID unlocking defaults off');
vars.set('SMARTLOCK_SUPABASE_RFID_UNLOCK_ENABLED','true');
const result=run('lookup_result',fromDB);
assert.deepEqual(result[0].payload,{action:'command',command:'UNLOCK'});
assert.equal(result[0].smartlockOrigin,'rfid');
assert.deepEqual(result[0].rfid,actions[1]._sb.rfid);
assert.ok(!String(result[0].topic||'').endsWith('/command'),'direct MQTT bypass');
assert.ok(run('prepare_insert',result[1]).url.includes('/rest/v1/access_logs'));
for(const bad of [{statusCode:500},{payload:[]},{payload:[{uid:complete.uid,enabled:false}]},{payload:[{uid:'CCDD0011',enabled:true}]},{payload:'{"invalid":true}'}]){
    assert.notEqual(run('lookup_result',{...fromDB,...bad})?.[0]?.payload.command,'UNLOCK');
}
const face={type:'face_event',source:'esp32_camera',camera_id:'ov3660',session_id:'be5d121aa39d4bb099f667042dcbeb5f',scan_id:'a'.repeat(24),frame_seq:1,result:'RECOGNIZED',face_count:1,person_id:'user01',distance:40,threshold:65,door_action:'NONE',timestamp:new Date(now).toISOString()};
const logFace=run('normalize',{topic:'smartlock/group23/private/face_event',payload:face});
assert.equal(logFace?.[0]?.payload.event_type,'face_recognized');
assert.ok(!logFace?.[1]&&!logFace?.[2],'face logging has no actuation path');
assert.ok(!run('normalize',{topic:'smartlock/group23/private/face_event',payload:{...face,timestamp:new Date(now-123000).toISOString()}}));
const tamper={...complete,event:'tamper_vibration',source:'sw420_sensor',event_id:session+'-000088'};
delete tamper.uid;
const incident=run('normalize',{topic:mqtt,payload:tamper});
assert.equal(incident?.[0]?.payload.severity,'critical');
assert.ok(incident?.[2]);
assert.ok(!run('normalize',{topic:mqtt,payload:tamper})?.[2],'duplicate tamper event must not request duplicate camera snapshot');
const capture=run('capture_prepare',incident[2]);
assert.match(capture.url,/\/capture$/);
const jpeg=Buffer.concat([Buffer.from([255,216]), Buffer.alloc(150), Buffer.from([255,217])]);
const upload=run('capture_result',{...capture,statusCode:200,payload:jpeg});
assert.match(upload.url,/\/storage\/v1\/object\/smartlock-events\/events\//);
assert.ok(Buffer.isBuffer(upload.payload));
const upsert=run('storage_result',{...upload,statusCode:201,payload:''});
assert.match(upsert.payload,/image_path/);
assert.equal(JSON.parse(upsert.payload).event_key,incident[0].payload.event_key);
const logResult=run('insert_result',{...upsert,statusCode:201,payload:''});
assert.ok(logResult);
const history=run('history_request',{payload:{action:'refresh'}});
assert.ok(history?.[0]?.url.includes('limit=50'));
const historyResult=run('history_result',{statusCode:200,payload:[{received_at:new Date(now).toISOString(),event_type:'rfid_scan',device_id:device,severity:'info',uid:complete.uid}]});
assert.ok(!JSON.stringify(historyResult).includes(complete.uid));
console.log('PASS: RFID requests only through the common guard; stale and invalid input, private event images, text POST body, and sanitized Supabase history');
