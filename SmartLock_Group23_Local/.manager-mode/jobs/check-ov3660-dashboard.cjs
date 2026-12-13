const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const vm = require('node:vm');

const read = file => JSON.parse(readFileSync(file, 'utf8'));
const base = read('node-red/SmartLock_Dashboard2_Local.json');
const addon = read('node-red/SmartLock_Camera_OV3660.json');
assert.equal(addon.length, 3);
const allIds = [...base, ...addon].map(node => node.id);
assert.equal(new Set(allIds).size, allIds.length, 'every imported ID must be unique');
const tab = addon.find(node => node.type === 'tab');
const group = addon.find(node => node.type === 'ui-group');
const widget = addon.find(node => node.type === 'ui-template');
assert.ok(tab && !tab.disabled && group && widget);
assert.equal(group.page, base.find(node => node.type === 'ui-page').id);
assert.equal(widget.z, tab.id);
assert.equal(widget.group, group.id);
assert.equal(widget.templateScope, 'local');
assert.deepEqual(widget.wires, [[]]);
assert.match(widget.format, /<img\b[^>]*\bv-if=/s);
assert.match(widget.format, /@error=/);
assert.match(widget.format, /@load=/);

const script = widget.format.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(script, 'Options API script is required');
const data = new Map();
const localStorage = {
    getItem(key) { return data.get(key) ?? null; },
    setItem(key, value) { data.set(key, value); }
};
const component = vm.runInNewContext(script[1].replace(/\bexport\s+default/, 'component ='), {
    URL, setTimeout, clearTimeout, localStorage, window: {localStorage, setTimeout, clearTimeout}
});
const mount = () => {
    const instance = {...component.data(), $refs: {}, $nextTick: callback => callback()};
    for (const [name, fn] of Object.entries(component.methods)) instance[name] = fn.bind(instance);
    component.mounted?.call(instance);
    return instance;
};
const widgetTest = mount();
try {
    assert.equal(widgetTest.activeSrc, '');
    assert.equal(widgetTest.streamUrl, '');
    for (const url of ['javascript:alert(1)', 'http://example.com:81/stream', 'http://user:secret@192.168.1.13:81/stream', 'http://192.168.1.13:81/capture', 'http://172.32.0.1/stream']) {
        widgetTest.streamUrl = url;
        widgetTest.startStream();
        assert.equal(widgetTest.activeSrc, '', 'must reject ' + url);
    }
    const initial = 'http://10.206.252.244:81/stream';
    widgetTest.streamUrl = initial;
    widgetTest.startStream();
    assert.equal(new URL(widgetTest.activeSrc).pathname, '/stream');
    assert.equal(new URL(widgetTest.activeSrc).host, '10.206.252.244:81');
    const first = widgetTest.activeSrc;
    widgetTest.retryStream();
    assert.notEqual(widgetTest.activeSrc, first, 'each retry must make a fresh request');
    widgetTest.stopStream();
    assert.equal(widgetTest.activeSrc, '');
    const reloaded = mount();
    try {
        assert.equal(reloaded.streamUrl, initial);
        assert.equal(reloaded.activeSrc, '', 'restoring a URL must not start streaming');
        reloaded.streamUrl = 'http://127.0.0.1:9081/stream';
        reloaded.startStream();
        assert.equal(new URL(reloaded.activeSrc).host, '127.0.0.1:9081');
    } finally {
        component.beforeUnmount.call(reloaded);
        assert.equal(reloaded.activeSrc, '');
    }
} finally {
    component.beforeUnmount.call(widgetTest);
}
console.log('PASS: import wiring, LAN URL validation, start/stop/retry, URL persistence, and unmount');