const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const {createServer} = require('node:net');
const path = require('node:path');
const {tmpdir} = require('node:os');
const {spawn} = require('node:child_process');

const install = 'C:/Users/Admin/AppData/Roaming/npm/node_modules/node-red';
const dashboardPackage = 'C:/Users/Admin/.node-red/node_modules/@flowfuse/node-red-dashboard';
const mqtt = require(path.join(install, 'node_modules/mqtt'));
const mqttPacket = require(path.join(install, 'node_modules/mqtt-packet'));
const privateFace = 'smartlock/group23/private/face_event';
const prefix = 'smartlock/hoc_duong/esp32_door_01/';
const read = topic => fs.readFile(topic, 'utf8').then(JSON.parse);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(predicate, description) {
    const deadline = Date.now() + 12000;
    while (Date.now() < deadline) {
        if (predicate()) return;
        await sleep(75);
    }
    throw Error('Timed out: ' + description);
}

function matches(pattern, topic) {
    const filter = pattern.split('/');
    const levels = topic.split('/');
    for (const [idx, part] of filter.entries()) {
        if (part === '#') return true;
        if (part !== '+' && part !== levels[idx]) return false;
    }
    return filter.length === levels.length;
}
const permissions = {
    runtime: {read:[privateFace,prefix+'+'], write:[prefix+'command']},
    ai: {read:[],write:[privateFace]},
    device: {read:[prefix+'command'],write:[prefix+'telemetry',prefix+'event']}
};
async function localBroker(protectedPort) {
    const subscriptions = [];
    const allPublish = [];
    const sockets = new Set();
    const clients = new Set();
    const server = createServer(socket => {
        sockets.add(socket);
        socket.on('close', () => sockets.delete(socket));
        socket.on('error', () => {});
        let session = null;
        const parser = mqttPacket.parser({protocolVersion:4});
        const send = packet => { if (!socket.destroyed) socket.write(mqttPacket.generate(packet, {protocolVersion:4})); };
        parser.on('error', () => socket.destroy());
        socket.on('data', data => parser.parse(data));
        parser.on('packet', packet => {
            if (packet.cmd === 'connect') {
                const auth = protectedPort ? permissions[packet.username] : {read:['#'],write:['#']};
                const expected = packet.username + '-fixture';
                if (!auth || protectedPort && packet.password?.toString() !== expected) {
                    send({cmd:'connack', returnCode:5, sessionPresent:false});
                    socket.end();
                    return;
                }
                session = {auth, send, filters:[]};
                clients.add(session);
                socket.once('close', () => clients.delete(session));
                send({cmd:'connack', returnCode:0, sessionPresent:false});
                return;
            }
            if (!session) return;
            if (packet.cmd === 'pingreq') send({cmd:'pingresp'});
            if (packet.cmd === 'disconnect') socket.end();
            if (packet.cmd === 'subscribe') {
                const granted = packet.subscriptions.map(subscription => {
                    const allowed = session.auth.read.some(filter => matches(filter, subscription.topic));
                    if (allowed) {
                        session.filters.push(subscription.topic);
                        subscriptions.push(subscription.topic);
                    }
                    return allowed ? 0 : 128;
                });
                send({cmd:'suback', messageId:packet.messageId, granted});
            }
            if (packet.cmd !== 'publish') return;
            if (packet.qos === 1) send({cmd:'puback', messageId:packet.messageId});
            if (!session.auth.write.some(filter => matches(filter,packet.topic))) return;
            allPublish.push({topic:packet.topic, payload:packet.payload.toString()});
            for (const client of clients) {
                if (client.filters.some(filter=>matches(filter,packet.topic))) {
                    client.send({cmd:'publish', topic:packet.topic, payload:packet.payload, qos:0, retain:packet.retain});
                }
            }
        });
    });
    await new Promise((resolve,reject) => {
        server.once('error',reject);
        server.listen(0,'127.0.0.1',resolve);
    });
    return {
        subscriptions, allPublish, port:server.address().port,
        close() { for (const socket of sockets) socket.destroy(); server.close(); }
    };
}

async function main() {
    const project = process.cwd();
    const temp = await fs.mkdtemp(path.join(tmpdir(),'smartlock-face-integration-'));
    const configs = await read(path.join(project,'node-red/SmartLock_Dashboard2_Local.json'));
    const w12 = await read(path.join(project,'node-red/SmartLock_Face_W12.json'));
    const demo = await localBroker(false);
    const secure = await localBroker(true);
    const shutdown = [];
    let processLog = '';
    try {
        const privateBroker = configs.find(n=>n.id==='sl23_private_lock_broker_20261213');
        const demoBroker = configs.find(n=>n.id==='sl23_local_dash_broker_20261205');
        Object.assign(privateBroker,{broker:'127.0.0.1',port:secure.port,usetls:false,protocolVersion:'4'});
        Object.assign(demoBroker,{broker:'127.0.0.1',port:demo.port,usetls:false,protocolVersion:'4'});
        const tab = configs.find(n=>n.id==='sl23_local_dash_tab_20261205');
        Object.assign(tab.env.find(item=>item.name==='SMARTLOCK_DEVICE'), {value:'real'});
        Object.assign(tab.env.find(item=>item.name==='SMARTLOCK_FACE_AUTO_UNLOCK'), {value:'true'});
        Object.assign(tab.env.find(item=>item.name==='SMARTLOCK_FACE_ALLOWED_IDS'), {value:'user01'});
        await fs.writeFile(path.join(temp,'flows.json'),JSON.stringify([...configs,...w12]));
        await fs.writeFile(path.join(temp,'flows_cred.json'),JSON.stringify({
            [privateBroker.id]:{user:'runtime',password:'runtime-fixture'}
        }));
        await fs.writeFile(path.join(temp,'settings.js'),
            "module.exports={uiHost:'127.0.0.1',uiPort:0,flowFile:'flows.json',httpAdminRoot:false,credentialSecret:false,telemetryEnabled:false};");
        const scope = path.join(temp,'node_modules','@flowfuse');
        await fs.mkdir(scope,{recursive:true});
        await fs.symlink(dashboardPackage,path.join(scope,'node-red-dashboard'),'junction');
        await fs.writeFile(path.join(temp,'package.json'),JSON.stringify({name:'smartlock-test',private:true,dependencies:{'@flowfuse/node-red-dashboard':'1.36.0'}}));
        const runtime = spawn(process.execPath,[path.join(install,'red.js'),'--userDir',temp,'--settings',path.join(temp,'settings.js'),'--no-telemetry'],{windowsHide:true});
        shutdown.push(()=>runtime.kill());
        runtime.stdout.on('data', data=>processLog+=data);
        runtime.stderr.on('data', data=>processLog+=data);
        await waitFor(()=>secure.subscriptions.includes(privateFace)&&secure.subscriptions.includes(prefix+'+'),'Node-RED authenticated subscriptions');
        function connect(broker, username) {
            return new Promise((resolve,reject)=>{
                const client = mqtt.connect('mqtt://127.0.0.1:'+broker.port,{username,password:username+'-fixture',reconnectPeriod:0,connectTimeout:3500});
                shutdown.push(()=>client.end(true));
                client.once('connect',()=>resolve(client));
                client.once('error',reject);
            });
        }
        const [external, ai, device] = await Promise.all([connect(demo,'public'),connect(secure,'ai'),connect(secure,'device')]);
        const commands = [];
        device.on('message',(topic,data)=>{if(topic===prefix+'command')commands.push(JSON.parse(data.toString()));});
        await new Promise((resolve,reject)=>device.subscribe(prefix+'command',err=>err?reject(err):resolve()));
        const sendFace = (client, i, overrides={}) => client.publish(privateFace,JSON.stringify({
            type:'face_event',source:'esp32_camera',camera_id:'ov3660',person_id:'user01',
            result:'RECOGNIZED',face_count:1,distance:34,threshold:65,door_action:'NONE',
            session_id:'be5d121aa39d4bb099f667042dcbeb5f',frame_seq:i,timestamp:new Date().toISOString(),...overrides
        }));
        const sendState = (lock_state,source) => device.publish(prefix+'telemetry',JSON.stringify({
            device_id:'esp32_door_01',door_state:'closed',lock_state,source
        }));
        // Model the real device reporting after the Dashboard's deploy-time reset.
        const initialize = configs.find(node => node.id === 'sl23_local_init_inject_20261205');
        await sleep((initialize.onceDelay || 0.1) * 1000 + 350);
        sendState('locked','heartbeat');
        for (const i of [1,2,3]) sendFace(external,i);
        await sleep(450);
        assert.equal(commands.length,0,'public broker cannot reach servo command');
        for (const i of [1,2,3]) sendFace(ai,i);
        await waitFor(()=>commands.length===1,'authorized face triggers exactly one broker command');
        assert.deepEqual(commands,[{action:'unlock'}]);
        for (const i of [4,5,6]) sendFace(ai,i);
        await sleep(450);
        assert.equal(commands.length,1);
        assert.equal(demo.allPublish.some(evt=>evt.topic===prefix+'command'),false,'private actuator topic stays off demo broker');
        sendState('unlocked','web_command');
        await sleep(300);
        console.log('PASS: isolated Node-RED runtime with two loopback MQTT brokers, authenticated face-to-command, zero public actuation and no repeated unlock');
    } catch (e) {
        console.error(processLog.slice(-3500));
        throw e;
    } finally {
        while (shutdown.length) shutdown.pop()();
        secure.close();
        demo.close();
    }
}
main().catch(e=>{console.error(e);process.exitCode=1;});