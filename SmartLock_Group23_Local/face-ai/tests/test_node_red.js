const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
const nodes = JSON.parse(fs.readFileSync(path.join(root, 'node-red/SmartLock_Face_W12.json'), 'utf8'));
const base = JSON.parse(fs.readFileSync(path.join(root, 'node-red/SmartLock_Dashboard2_Local.json'), 'utf8'));
const known = new Set(base.map(n => n.id));
const topic = 'smartlock/group23/duong2026/demo/face_event';
assert.equal(nodes.filter(n=>n.type==='tab').length,1);
assert.equal(nodes.some(n=>known.has(n.id)),false,'the add-on must use unique node IDs');
assert.ok(!nodes.some(n=>['ui-base','ui-page','ui-group','mqtt-broker','mqtt out'].includes(n.type)));
const input = nodes.find(n=>n.type==='mqtt in');
assert.equal(input.topic,topic);
assert.equal(input.broker,'sl23_local_dash_broker_20261205');
const widget = nodes.find(n=>n.type==='ui-template');
assert.equal(widget.group,'sl23_local_dash_group_20261205');
assert.match(widget.format,/W12/);
assert.match(widget.format,/\bstatus\b/);
const handler = nodes.find(n=>n.id==='sl23_w12_event_state');
assert.ok(input.wires.flat().includes(handler.id));
assert.ok(handler.wires.flat().includes(widget.id));
assert.ok(nodes.some(n=>n.type==='status' && n.scope.includes(input.id) && n.wires.flat().includes(handler.id)));
assert.ok(nodes.some(n=>n.type==='inject' && n.wires.flat().includes(handler.id)));
const reduce = new Function('msg','context','node','Buffer','Date',handler.func);
let time = Date.parse('2026-12-09T03:00:00Z');
const TestDate = class extends Date {static now(){return time}};
const memory = new Map();
const context = {get:k=>memory.get(k),set:(k,v)=>memory.set(k,v)};
const send = msg=>reduce(msg,context,{status(){}},Buffer,TestDate)?.payload;
const tick = () => send({topic:'__w12_tick'});
const event = (body={})=>({
  type:'face_event',source:'image',result:'RECOGNIZED',person_id:'user01',distance:42,
  threshold:65,face_count:1,timestamp:new Date(time).toISOString(),door_action:'NONE',...body
});
assert.equal(tick().status,'WAITING');
assert.equal(send({topic,payload:event(),retain:true})?.status ?? tick().status,'WAITING');
assert.equal(send({topic,payload:JSON.stringify(event())}).status,'ONLINE');
assert.equal(tick().last.person_id,'user01');
assert.equal(tick().history.length,1);
for (const source of ['constructor','__proto__','toString']) {
  assert.equal(send({topic,payload:event({source})})?.history?.length ?? tick().history.length,1);
}

assert.equal(send({topic,payload:event({door_action:'UNLOCK'})})?.history?.length ?? tick().history.length,1);
assert.equal(send({topic,payload:'{invalid'})?.history?.length ?? tick().history.length,1);
assert.equal(send({topic,payload:event({result:'ERROR',person_id:null,distance:null,face_count:0})}).status,'ERROR');
assert.equal(tick().history.length,2);
assert.equal(send({status:{fill:'red',text:'node-red:common.status.disconnected'}}).status,'MQTT_OFFLINE');
assert.equal(send({status:{fill:'green',text:'node-red:common.status.connected'}}).status,'WAITING');
assert.equal(send({topic,payload:{type:'face_status',status:'ONLINE',timestamp:new Date(time).toISOString()}}).status,'ONLINE');
time+=16000;
assert.equal(tick().status,'AI_OFFLINE');
console.log('PASS: W12 add-on integration, schema, event history, broker status, AI timeout and isolated control');
