
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const root=process.argv[2]||process.cwd();
const read=rel=>fs.readFileSync(path.join(root,rel),'utf8').replace(/\r\n/g,'\n').trim();
const file='node-red/SmartLock_Group23.json';
const contents=read(file);
const nodes=JSON.parse(contents);
assert.ok(Array.isArray(nodes));
const index=new Map(nodes.map(n=>[n.id,n]));
assert.equal(index.size,nodes.length,'unique node IDs');
const get=id=>{assert.ok(index.has(id),'missing node '+id);return index.get(id);};
const ids=pattern=>nodes.filter(n=>pattern.test(n.type));
for(const n of nodes){
  for(const list of n.wires||[])for(const id of list)get(id);
  for(const group of ['links','scope'])for(const id of n[group]||[])get(id);
  for(const key of ['z','page','group','ui','theme','broker'])if(typeof n[key]==='string'&&n[key]&&!(n.type==='mqtt-broker'&&key==='broker'))get(n[key]);
  if(n.type==='function'){assert.equal(n.outputs,n.wires.length,n.id); new Function('msg',n.func);}
}
assert.equal(ids(/^ui-base$/).length,1);
assert.deepEqual(ids(/^ui-page$/).map(n=>n.path).sort(),['/camera','/history','/panel']);
assert.equal(ids(/^mqtt-broker$/).length,1);
assert.equal(ids(/^mqtt-broker$/)[0].broker,'127.0.0.1');
assert.ok(!/wokwi|test\.mosquitto\.org|duong2026\/demo|W05_MQTT/i.test(contents),'no simulation flow in production export');
assert.ok(!/sb_secret_[\w-]{12,}|-----BEGIN [A-Z ]+PRIVATE KEY-----|[\w.+-]+@(gmail|outlook|yahoo)\.com\b/i.test(contents),'private config should stay outside export');
assert.ok(nodes.every(n=>!Object.hasOwn(n,'credentials')),'credentials absent');
assert.ok(nodes.filter(n=>n.type==='tab').flatMap(n=>n.env||[]).every(e=>!e.name.includes('KEY')&&!/PASSWORD|SMARTLOCK_EMAIL_TO/.test(e.name)));
assert.ok(!nodes.some(n=>n.type==='inject'&&(n.id==='70a2f8f1efdbd8e5'||n.id==='ec3bfa672946eab5'||/manual.test|email.test/.test(n.id))),'production has no side-effect testing injects');

const base='smartlock/hoc_duong/esp32_door_01/';
const privatePrefix='smartlock/group23/private/';
const out=ids(/^mqtt out$/);
assert.deepEqual(out.map(n=>n.topic).sort(),[base+'command',privatePrefix+'face_scan/request'].sort());
assert.ok(out.every(n=>[false,'false'].includes(n.retain)));
const guard=get('sl23_local_command_20261205');
const cmd=out.find(n=>n.topic===base+'command');
assert.deepEqual(guard.wires[0],[cmd.id]);
assert.ok(nodes.every(n=>n.id===guard.id||!n.wires?.flat().includes(cmd.id)),'only guard sends command');
const ingress=get('sl23_web_intent_20261215');
const dashboard=get('sl23_local_ui_template_20261205');
assert.deepEqual(dashboard.wires.flat(),[ingress.id]);
assert.deepEqual(ingress.wires.flat(),[guard.id]);
assert.deepEqual(get('sl23_face_unlock_policy_20261213').wires.flat(),[guard.id]);
const auth=get('sl23_sb_lookup_result');
const rfidOut=get('sl23_sb_rfid_intent_out_20261215');
const rfidIn=get('sl23_rfid_intent_in_20261215');
assert.deepEqual(auth.wires[0],[rfidOut.id]);
assert.deepEqual(rfidOut.links,[rfidIn.id]);
assert.deepEqual(rfidIn.wires.flat(),[guard.id]);
const rfidAlert=get('sl23_sb_rfid_alert_out_20261215');
assert.ok(auth.wires[1].includes('sl23_sb_insert_prepare'));
assert.ok(auth.wires[1].includes(rfidAlert.id));
assert.ok(rfidAlert.links.map(id=>get(id)).some(n=>n.wires.flat().includes('sl23_email_gate')));
const reduction=get('sl23_local_telemetry_20261205');
const bridge=get('sl23_mqtt_disconnect_guard_20261215');
const monitor=get('sl23_mqtt_connection_status_20261215');
assert.deepEqual(monitor.scope,['sl23_local_real_mqtt_in_20261205']);
assert.deepEqual(monitor.wires,[[bridge.id]]);
assert.deepEqual(bridge.wires,[[reduction.id]]);
const localAvailability=new Function('msg','flow',bridge.func);
const liveId='ab'.repeat(16);
const inputStatus={id:'sl23_local_real_mqtt_in_20261205'};
const state={get:key=>key==='sl23_dashboard_state'?{sessionId:liveId}:undefined};
assert.ok(!localAvailability({status:{source:inputStatus,fill:'green',text:'node-red:common.status.connected'}},state));
const disconnected=localAvailability({status:{source:inputStatus,fill:'red',text:'node-red:common.status.disconnected'}},state);
assert.equal(disconnected.topic,base+'availability');
assert.deepEqual(disconnected.payload,{v:1,device_id:'esp32_door_01',session_id:liveId,online:false});
const audit=get('sl23_ack_audit_out_20261215');
assert.ok(reduction.wires[1].includes(audit.id));
assert.ok(audit.links.map(id=>get(id)).some(n=>n.wires.flat().includes('sl23_sb_normalize')));
for(const type of ['telemetry','availability','ack']){
   assert.ok(ids(/^mqtt in$/).some(n=>n.topic===base+type&&n.wires.flat().includes(reduction.id)),
     'authoritative '+type+' input wired to telemetry reducer');
}
const camera=get('sl23_cam_ov3660_tpl_20261213');
assert.match(camera.format,/Nhận diện gương mặt/u);
assert.match(camera.format,/\/capture/);
assert.match(camera.format,/mjpeg/i);
assert.ok(ids(/^ui-base$/)[0].includeClientData);
assert.ok(ids(/^ui-base$/)[0].acceptsClientConfig.includes('ui-template'));
assert.equal(get('sl23_sb_log_post').ret,'txt');
assert.equal(get('sl23_sb_image_log_post').ret,'txt');
assert.equal(get('sl23_sb_rfid_get').ret,'obj');
assert.equal(get('sl23_sb_history_get').ret,'obj');
assert.equal(get('sl23_sb_capture_get').ret,'bin');
const email=get('sl23_email_send');
assert.equal(email.server,'smtp.gmail.com');
assert.equal(String(email.port),'465');
assert.equal(email.secure,true);
assert.equal(email.tls,true);
assert.equal(email.name,'');
const core={
  sl23_local_command_20261205:'node-red/function_command.js',
  sl23_local_telemetry_20261205:'node-red/function_telemetry.js',
  sl23_local_init_20261205:'node-red/function_init.js',
  sl23_face_unlock_policy_20261213:'node-red/function_face_unlock.js',
  sl23_face_scan_session_20261214:'node-red/function_face_scan_session.js',
  sl23_sb_normalize:'supabase/functions/normalize.js',sl23_sb_lookup_result:'supabase/functions/lookup_result.js',
  sl23_email_gate:'node-red/function_email_gate.js',
};
for(const [id,src] of Object.entries(core))assert.equal(get(id).func.replace(/\r\n/g,'\n').trim(),read(src),id+' must match reviewed source');
assert.equal(dashboard.format.replace(/\r\n/g,'\n').trim(),read('node-red/dashboard_ui_template.vue'));
const acl=read('config/mqtt.acl.example');
const ai=acl.split(/^user face_ai_ov3660\s*$/m)[1]?.split(/^user /m)[0]||'';
assert.match(ai,/topic read smartlock\/group23\/private\/face_scan\/request/);
assert.match(ai,/topic write smartlock\/group23\/private\/face_event/);
assert.doesNotMatch(ai,/topic\s+(?:write|readwrite)\s+.*(?:command|[#\+])/);
const firmware=read('firmware/src/main.cpp');
assert.match(firmware,/esp32_door_01\/command/);
assert.match(read('supabase/schema.sql'),/smartlock-events'.*,false/);
console.log('PASS: one Dashboard, references, all private MQTT paths, single actuation gate, ACK audit, camera, Supabase and Gmail settings');
