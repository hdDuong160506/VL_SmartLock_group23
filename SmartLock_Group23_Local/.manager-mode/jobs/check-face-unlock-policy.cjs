const assert = require('node:assert/strict');
const fs = require('node:fs');

const run = new Function('msg', 'context', 'node', 'env', 'Date', fs.readFileSync('node-red/function_face_unlock.js', 'utf8'));
const config = {
    SMARTLOCK_FACE_AUTO_UNLOCK: 'true',
    SMARTLOCK_FACE_CAMERA_ID: 'ov3660',
    SMARTLOCK_FACE_ALLOWED_IDS: 'user01,user02'
};
const session = 'be5d121aa39d4bb099f667042dcbeb5f';
const replaced = 'aa5d121aa39d4bb099f667042dcbeb5f';
const privateTopic = 'smartlock/group23/private/face_event';
function fixture(overrides = {}) {
    let now = 1700000000000;
    class Clock extends Date {
        static now() { return now; }
    }
    const state = new Map();
    const env = {get: key => ({...config, ...overrides})[key]};
    const context = {get: key => state.get(key), set: (key, value) => state.set(key, value)};
    function submit(seq, fields = {}, envelope = {}) {
        const msg = {
            topic: privateTopic,
            retain: false,
            payload: {
                type:'face_event', source:'esp32_camera', camera_id:'ov3660', timestamp:new Date(now).toISOString(),
                session_id:session, frame_seq:seq, result:'RECOGNIZED', person_id:'user01',
                distance:42, threshold:65, face_count:1, door_action:'NONE', ...fields
            },
            ...envelope
        };
        return run(msg, context, {warn() {}, status() {}, error() {}}, env, Clock);
    }
    return {submit, advance: millis => {now += millis}};
}
const none = (value) => assert.equal(value, null);
const accepted = (value) => {
    assert.equal(value?.payload?.action, 'command');
    assert.equal(value?.payload?.command, 'UNLOCK');
    assert.equal(value?.smartlockOrigin, 'face');
};
const empty = {result:'NO_FACE', person_id:null, distance:null, face_count:0};
{
    const {submit, advance} = fixture();
    none(submit(1));
    none(submit(1));
    none(submit(2));
    accepted(submit(3));
    none(submit(4));
    none(submit(5, {result:'ERROR', person_id:null, face_count:0}));
    advance(8100);
    none(submit(1, {session_id:replaced}));
    none(submit(2, {session_id:replaced}));
    none(submit(3, {session_id:replaced}));
    none(submit(4, {...empty, session_id:replaced}));
    none(submit(5, {...empty, session_id:replaced}));
    none(submit(6, {session_id:replaced}));
    none(submit(7, {session_id:replaced}));
    accepted(submit(8, {session_id:replaced}));
}
{
    const {submit} = fixture();
    none(submit(1));
    none(submit(2, {result:'UNKNOWN', person_id:null, distance:90}));
    none(submit(3));
    none(submit(5));
    none(submit(6));
    accepted(submit(7));
}
for (const [fields, envelope] of [
    [{source:'image'},{}], [{source:'test'},{}], [{source:'webcam'},{}],
    [{camera_id:'unknown'},{}], [{person_id:'stranger'},{}], [{face_count:2},{}],
    [{timestamp:'2000-01-01T00:00:00Z'},{}], [{distance:99},{}],
    [{},{retain:true}], [{},{topic:'smartlock/group23/duong2026/demo/face_event'}]
]) {
    const {submit} = fixture();
    for (const seq of [1,2,3,4]) none(submit(seq, fields, envelope));
}
for (const env of [{SMARTLOCK_FACE_AUTO_UNLOCK:'false'}, {SMARTLOCK_FACE_ALLOWED_IDS:''}]) {
    const {submit} = fixture(env);
    for (const seq of [1,2,3,4]) none(submit(seq));
}
console.log('PASS: new frames, source/identity/freshness, stale/gaps/duplicates, latch/no-face, cooldown, deny by default');