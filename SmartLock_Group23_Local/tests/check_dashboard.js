const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.join(__dirname, '..');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const nodes = JSON.parse(read('node-red/SmartLock_Dashboard2_Local.json'));
const find = id => nodes.find(node => node.id === id);
const peer = 'smartlock/hoc_duong/esp32_door_01/';
const norm = text => text.trim().replace(/\r\n/g, '\n');
assert.equal(nodes.filter(node => node.type === 'ui-page').length, 1);
assert.equal(nodes.find(node => node.type === 'ui-page').path, '/panel');
const inputs = nodes.filter(node => node.type === 'mqtt in');
assert.equal(inputs.length, 1, 'subscribe only to the physical ESP32');
assert.equal(inputs[0].topic, peer + '+');
assert.ok(inputs[0].wires.flat().includes('sl23_local_telemetry_20261205'));
for (const [file,id,field] of [
  ['function_init.js','sl23_local_init_20261205','func'],
  ['function_command.js','sl23_local_command_20261205','func'],
  ['function_telemetry.js','sl23_local_telemetry_20261205','func'],
  ['dashboard_ui_template.vue','sl23_local_ui_template_20261205','format']
]) {
  const code = find(id)[field];
  assert.equal(norm(code), norm(read('node-red/' + file)));
  assert.doesNotMatch(code, /Wokwi|SMARTLOCK_DEVICE|demo\/|ACK_MATCHED/i);
}
assert.ok(!nodes.find(n=>n.type==='tab').env?.some(e=>e.name==='SMARTLOCK_DEVICE'));
assert.ok(!fs.existsSync(path.join(root,'firmware','wokwi.toml')));
assert.ok(!fs.existsSync(path.join(root,'firmware','diagram.json')));
const sketch = read('firmware/src/main.cpp');
for (const expression of [/MFRC522/, /GREEN_LED_PIN\s*=\s*32/, /RED_LED_PIN\s*=\s*33/, /wifi_secrets\.h/]) {
  assert.match(sketch, expression);
}
assert.doesNotMatch(sketch, /WIFI_PASSWORD\s*=\s*"[^"\r\n]+"/);
assert.match(read('firmware/.gitignore'), /wifi_secrets\.h/);
assert.match(read('firmware/platformio.ini'), /MFRC522/i);
assert.ok(fs.existsSync(path.join(root,'firmware','include','wifi_secrets.example.h')));
const memory = new Map();
const flow = {get: name => memory.get(name), set: (name,value) => memory.set(name,value)};
const node = {warn() {}, status() {}};
let timestamp = 1700000000000;
class TestDate extends Date { static now() { return timestamp; } }
const run = (name,msg) => new Function('msg','flow','node','Buffer','Date','env',find(name).func)(msg,flow,node,Buffer,TestDate,{get:()=> 'wokwi'});
const state = () => flow.get('sl23_dashboard_state');
const telemetry = (topic,payload,retain=false) => run('sl23_local_telemetry_20261205',{topic,payload,retain});
const command = cmd => run('sl23_local_command_20261205',{payload:{action:'command',command:cmd}})[0];
const packet = (extra={}) => ({device_id:'esp32_door_01',door_state:'closed',lock_state:'locked',source:'heartbeat',...extra});
run('sl23_local_init_20261205',{});
telemetry('smartlock/group23/duong2026/demo/heartbeat','ALIVE');
telemetry(peer+'telemetry', packet(), true);
telemetry(peer+'telemetry', {device_id:'esp32_door_01'});
assert.equal(state().online,false);
assert.equal(command('UNLOCK'),null);
telemetry(peer+'telemetry',packet({door_state:'open'}));
assert.equal(command('UNLOCK'),null);
telemetry(peer+'telemetry',packet());
const out = command('UNLOCK');
assert.equal(out.topic,peer+'command');
assert.deepEqual(JSON.parse(out.payload),{action:'unlock'});
assert.equal(out.retain,false);
assert.equal(command('LOCK'),null);
telemetry(peer+'telemetry',packet({lock_state:'unlocked'}));
assert.ok(state().pending);
telemetry(peer+'telemetry',packet({source:'web_command',lock_state:'unlocked'}));
assert.equal(state().pending,null);
assert.equal(state().bolt,'UNKNOWN');
assert.match(state().lastResult,/ESP32 báo/i);
assert.ok(command('LOCK'));
telemetry(peer+'events',{...packet({source:'web_command',door_state:'open'}),event:'lock_rejected_door_open'});
assert.equal(state().pending,null);
assert.equal(state().door,'OPEN');
assert.match(state().lastResult,/TỪ CHỐI/);
telemetry(peer+'telemetry',packet());
assert.ok(command('UNLOCK'));
timestamp+=8100;
telemetry(peer+'telemetry',packet({source:'web_command',lock_state:'unlocked'}));
assert.match(state().lastResult,/CHƯA NHẬN PHẢN HỒI/);
timestamp+=61000;
telemetry('__tick',null);
assert.equal(state().online,false);
console.log('PASS: physical-only dashboard and firmware configuration, Reed, receipt, late packet, watchdog');