const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const base = read('node-red/SmartLock_Dashboard2_Local.json');
const addon = read('node-red/SmartLock_Camera_OV3660.json');
const dashboard = base.find(n => n.id === 'sl23_local_dash_page_20261205');
assert.equal(addon.length, 4);
const ids = [...base, ...addon].map(node => node.id);
assert.equal(new Set(ids).size, ids.length);
const tab = addon.find(n => n.type === 'tab');
const camera = addon.find(n => n.type === 'ui-page');
const group = addon.find(n => n.type === 'ui-group');
const widget = addon.find(n => n.type === 'ui-template');
assert.equal(tab.id, 'sl23_cam_ov3660_tab_20261213');
assert.equal(camera.id, 'sl23_cam_ov3660_page_20261213');
assert.equal(camera.name, 'Camera');
assert.equal(camera.path, '/camera');
assert.equal(camera.ui, dashboard.ui);
assert.equal(camera.theme, dashboard.theme);
assert.equal(camera.visible, true);
assert.equal(camera.disabled, false);
assert.equal(group.page, camera.id);
assert.equal(group.id, 'sl23_cam_ov3660_group_20261213');
assert.equal(widget.id, 'sl23_cam_ov3660_tpl_20261213');
assert.equal(widget.z, tab.id);
assert.equal(widget.group, group.id);
assert.deepEqual(widget.wires, [[]]);
assert.match(widget.format, /<img\b[^>]*\bv-if=/s);

const code = widget.format.match(/<script>([\s\S]*?)<\/script>/)[1].replace(/\bexport\s+default/, 'component =');
const store = new Map();
const localStorage = {getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value)};
const component = vm.runInNewContext(code, {URL, setTimeout, clearTimeout, localStorage, window: {localStorage}});
const mount = () => {
    const instance = {...component.data(), $refs: {}, $nextTick: callback => callback()};
    for (const [name, method] of Object.entries(component.methods)) instance[name] = method.bind(instance);
    component.mounted.call(instance);
    return instance;
};
const unmount = instance => {
    component.beforeUnmount.call(instance);
    assert.equal(instance.activeSrc, '');
};
const firstVisit = mount();
const address = 'http://10.206.252.244:81/stream';
try {
    assert.equal(firstVisit.activeSrc, '');
    firstVisit.streamUrl = 'http://example.com/stream';
    firstVisit.startStream();
    assert.equal(firstVisit.activeSrc, '');
    firstVisit.streamUrl = address;
    firstVisit.startStream();
    assert.equal(new URL(firstVisit.activeSrc).host, '10.206.252.244:81');
} finally {
    unmount(firstVisit);
}
const returnVisit = mount();
try {
    assert.equal(returnVisit.streamUrl, address);
    const first = returnVisit.activeSrc;
    assert.equal(new URL(first).host, '10.206.252.244:81');
    returnVisit.retryStream();
    assert.notEqual(returnVisit.activeSrc, first);
    returnVisit.stopStream();
    assert.equal(returnVisit.activeSrc, '');
} finally {
    unmount(returnVisit);
}
for (const key of store.keys()) store.set(key, 'http://example.com/stream');
const invalid = mount();
try {
    assert.equal(invalid.activeSrc, '');
} finally {
    unmount(invalid);
}
console.log('PASS: Camera page on existing Dashboard, first visit, saved URL autoplay, stop/retry and cleanup');