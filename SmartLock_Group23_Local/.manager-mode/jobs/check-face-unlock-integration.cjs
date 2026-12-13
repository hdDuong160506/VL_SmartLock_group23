const assert = require('node:assert/strict');
const fs = require('node:fs');
const read = path => JSON.parse(fs.readFileSync(path, 'utf8'));
const flows = read('node-red/SmartLock_Dashboard2_Local.json');
const w12 = read('node-red/SmartLock_Face_W12.json');
const byId = id => flows.find(node => node.id === id);
const main = byId('sl23_local_dash_tab_20261205');
assert.equal(main.env.find(row => row.name === 'SMARTLOCK_DEVICE').value, 'wokwi');
assert.equal(String(main.env.find(row => row.name === 'SMARTLOCK_FACE_AUTO_UNLOCK').value), 'false');
const demoId = 'sl23_local_dash_broker_20261205';
const privateId = 'sl23_private_lock_broker_20261213';
assert.notEqual(byId(privateId).broker, byId(demoId).broker);
assert.equal(byId('sl23_local_real_mqtt_in_20261205').broker, privateId);
const privateInput = byId('sl23_private_face_mqtt_in_20261213');
assert.equal(privateInput.broker, privateId);
assert.equal(privateInput.topic, 'smartlock/group23/private/face_event');
assert.equal(privateInput.datatype, 'json');
const policyId = 'sl23_face_unlock_policy_20261213';
const commandId = 'sl23_local_command_20261205';
assert.deepEqual(privateInput.wires, [[policyId]]);
assert.deepEqual(flows.filter(n => n.wires?.flat().includes(policyId)).map(n => n.id), [privateInput.id]);
assert.deepEqual(byId(policyId).wires, [[commandId]]);
const realOut = byId('sl23_local_real_mqtt_out_20261213');
const demoOut = byId('sl23_local_mqtt_out_20261205');
assert.equal(realOut.broker, privateId);
assert.equal(demoOut.broker, demoId);
const route = byId('sl23_local_command_route_20261213');
assert.equal(route.property, 'topic');
assert.ok(byId(commandId).wires[0].includes(route.id));
assert.ok(!byId(commandId).wires[0].includes(demoOut.id));
assert.ok(!byId(commandId).wires[0].includes(realOut.id));
assert.deepEqual(route.rules.map((r,i) => [r.t,r.v, route.wires[i]]).sort((a,b)=>a[1].localeCompare(b[1])), [
    ['eq','smartlock/group23/duong2026/demo/cmd',[demoOut.id]],
    ['eq','smartlock/hoc_duong/esp32_door_01/command',[realOut.id]]
]);
assert.equal(w12.find(n => n.id === 'sl23_w12_trusted_mqtt_in_20261213').broker, privateId);
const fn = (name, src) => new Function('msg','flow','node','Buffer','Date','env','context',src ?? fs.readFileSync('node-red/'+ name, 'utf8'));
const guard = fn('function_command.js');
assert.equal(byId(commandId).func.trim().replace(/\r\n/g,'\n'), fs.readFileSync('node-red/function_command.js','utf8').trim().replace(/\r\n/g,'\n'));
assert.equal(byId(policyId).func.trim().replace(/\r\n/g,'\n'), fs.readFileSync('node-red/function_face_unlock.js','utf8').trim().replace(/\r\n/g,'\n'));
const policy = fn('function_face_unlock.js');
const telemetry = fn('function_telemetry.js');
const map = new Map();
const faceMap = new Map();
const env = {get:n=>({SMARTLOCK_DEVICE:'real',SMARTLOCK_FACE_AUTO_UNLOCK:'true',SMARTLOCK_FACE_CAMERA_ID:'ov3660',SMARTLOCK_FACE_ALLOWED_IDS:'user01'})[n]};
const state = {deviceMode:'real',door:'CLOSED',online:true,lastHeartbeatTs:Date.now(),pending:null,logs:[]};
map.set('sl23_dashboard_state',state);
const stores = container => ({get:k=>container.get(k),set:(k,v)=>container.set(k,v)});
const run = (f,msg)=>f(msg,stores(map),{warn(){},status(){},error(){}},Buffer,Date,env,stores(faceMap));
const faceFrame = i => ({
    topic:privateInput.topic,
    retain:false,
    payload:{type:'face_event', source:'esp32_camera', camera_id:'ov3660', session_id:'be5d121aa39d4bb099f667042dcbeb5f',
        timestamp:new Date().toISOString(),person_id:'user01',result:'RECOGNIZED',distance:41,threshold:65,face_count:1,door_action:'NONE',frame_seq:i}
});
assert.equal(run(policy,faceFrame(1)),null);
assert.equal(run(policy,faceFrame(2)),null);
const intent = run(policy,faceFrame(3));
assert.equal(intent.smartlockOrigin,'face');
state.deviceMode='wokwi';
assert.equal(run(guard,intent)[0],null,'face intent in simulation must not use demo MQTT');
state.deviceMode='real';
state.door='OPEN';
assert.equal(run(guard,intent)[0],null);
state.door='CLOSED';
state.online=false;
assert.equal(run(guard,intent)[0],null);
state.online=true;
const sent = run(guard,intent)[0];
assert.deepEqual(JSON.parse(sent.payload),{action:'unlock'});
assert.equal(sent.topic,'smartlock/hoc_duong/esp32_door_01/command');
assert.equal(sent.retain,false);
assert.equal(run(guard,intent)[0],null,'a pending command prevents overlap');
run(telemetry,{topic:'smartlock/hoc_duong/esp32_door_01/telemetry',payload:{device_id:'esp32_door_01',door_state:'closed',lock_state:'unlocked',source:'web_command'}});
assert.equal(state.pending,null);
assert.match(state.lastResult,/ĐÃ MỞ KHÓA/);
assert.equal(JSON.parse(run(guard,{payload:{action:'command',command:'LOCK'}})[0].payload).action,'lock');
console.log('PASS: distinct MQTT routes, verified gate wiring, real-only face unlock, existing Reed/offline/pending/feedback and manual lock');