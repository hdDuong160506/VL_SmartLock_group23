const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const {createServer} = require('node:net');
const path = require('node:path');
const {tmpdir} = require('node:os');
const {spawn} = require('node:child_process');

const install = path.dirname(process.env.SMARTLOCK_TEST_NODE_RED || path.join(process.env.APPDATA,'npm','node_modules','node-red','red.js'));
const modules=path.join(process.env.SMARTLOCK_TEST_NODE_RED_USERDIR || path.join(process.env.USERPROFILE,'.node-red'),'node_modules');
const dashboardPackage=path.join(modules,'@flowfuse','node-red-dashboard');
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
    device: {read:[prefix+'command'],write:[prefix+'telemetry',prefix+'events',prefix+'ack',prefix+'availability']}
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

const openCdp = async (url) => {
    const socket = new WebSocket(url);
    await new Promise((resolve, reject) => {
        socket.addEventListener('open', resolve, {once: true});
        socket.addEventListener('error', reject, {once: true});
    });
    let messageId = 0;
    const pending = new Map();
    socket.addEventListener('message', (event) => {
        const message = JSON.parse(event.data);
        if (!pending.has(message.id)) return;
        const {resolve, reject, timer} = pending.get(message.id);
        pending.delete(message.id);
        clearTimeout(timer);
        if (message.error) reject(new Error(message.error.message));
        else resolve(message.result);
    });
    const call = (method, params = {}) => new Promise((resolve, reject) => {
        const id = ++messageId;
        const timer = setTimeout(() => {
            pending.delete(id);
            reject(new Error('CDP call timed out: ' + method));
        }, 12000);
        pending.set(id, {resolve, reject, timer});
        socket.send(JSON.stringify({id, method, params}));
    });
    return {call, close: () => socket.close()};
};
const chromeExe = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const scanRequest='smartlock/group23/private/face_scan/request';
const scanStatus='smartlock/group23/private/face_scan/status';
permissions.runtime.write.push(scanRequest);
permissions.runtime.read.push(scanStatus);
permissions.ai.read.push(scanRequest);
permissions.ai.write.push(scanStatus);
async function until(check, label, timeout=25000) {
    const limit=Date.now()+timeout;
    let problem;
    while(Date.now()<limit){
        try { if(await check())return; } catch(e){problem=e;}
        await sleep(75);
    }
    throw Error('Timed out: '+label+(problem?' ('+problem.message+')':''));
}
async function randomPort(){
    const socket=createServer();
    await new Promise((resolve,reject)=>socket.once('error',reject).listen(0,'127.0.0.1',resolve));
    const port=socket.address().port;
    await new Promise(resolve=>socket.close(resolve));
    return port;
}
async function main(){
    const configs = await read(path.join(process.argv[2]||process.cwd(),'node-red','SmartLock_Group23.json'));
    const temp = await fs.mkdtemp(path.join(tmpdir(),'sl23-face-button-'));
    const secure = await localBroker(true);
    const shutdown=[];
    let cdp, runtimeLog='';
    const dashboardPort = await randomPort();
    try {
        const pb=configs.find(n=>n.id==='sl23_private_lock_broker_20261213');
        Object.assign(pb,{broker:'127.0.0.1',port:secure.port,usetls:false,protocolVersion:'4'});
        const tab = configs.find(n=>n.id==='sl23_local_dash_tab_20261205');
        const mail=configs.find(n=>n.id==='sl23_email_send');
        mail.server='127.0.0.1';
        mail.port=String(await randomPort());
        tab.env=[
            {name:'SMARTLOCK_FACE_AUTO_UNLOCK',type:'bool',value:'true'},
            {name:'SMARTLOCK_FACE_ALLOWED_IDS',type:'str',value:'user01'},
            {name:'SMARTLOCK_FACE_REQUIRE_SCAN',type:'bool',value:'true'},
        ];
        await fs.writeFile(path.join(temp,'flows.json'),JSON.stringify(configs));
        await fs.writeFile(path.join(temp,'flows_cred.json'),JSON.stringify({
            [pb.id]:{user:'runtime',password:'runtime-fixture'},
            sl23_email_send:{userid:'test@example.invalid',password:'smtp-fixture'}
        }));
        await fs.writeFile(path.join(temp,'settings.js'),"module.exports={uiHost:'127.0.0.1',flowFile:'flows.json',httpAdminRoot:false,credentialSecret:false};");
        const scope=path.join(temp,'node_modules','@flowfuse');
        await fs.mkdir(scope,{recursive:true});
        await fs.symlink(dashboardPackage,path.join(scope,'node-red-dashboard'),'junction');
        const emailDir=path.join(modules,'node-red-node-email');
        await fs.symlink(emailDir,path.join(temp,'node_modules','node-red-node-email'),'junction');
        await fs.writeFile(path.join(temp,'package.json'),JSON.stringify({name:'sl23-face-button-test',private:true,dependencies:{'@flowfuse/node-red-dashboard':'1.36.0','node-red-node-email':'5.2.5'}}));
        const runtime=spawn(process.execPath,[path.join(install,'red.js'),'--userDir',temp,'--settings',path.join(temp,'settings.js'),'--port',String(dashboardPort),'--no-telemetry'],{windowsHide:true,env:{...process.env,SMARTLOCK_SUPABASE_ENABLED:'false',SMARTLOCK_EMAIL_ENABLED:'false'}});
        shutdown.push(()=>runtime.kill());
        runtime.stdout.on('data',d=>runtimeLog+=d);
        runtime.stderr.on('data',d=>runtimeLog+=d);
        await until(()=>[scanStatus,privateFace,prefix+'telemetry',prefix+'availability',prefix+'ack'].every(x=>secure.subscriptions.includes(x)),'subscribed Node-RED');
        function connect(username){
            return new Promise((resolve,reject)=>{
                const p=mqtt.connect('mqtt://127.0.0.1:'+secure.port,{username,password:username+'-fixture',reconnectPeriod:0,connectTimeout:3500});
                shutdown.push(()=>p.end(true));
                p.once('connect',()=>resolve(p));
                p.once('error',reject);
            });
        }
        const [ai,device]=await Promise.all([connect('ai'),connect('device')]);
        const requests=[],commands=[];
        ai.on('message',(topic,data)=>{if(topic===scanRequest)requests.push(JSON.parse(data));});
        device.on('message',(topic,data)=>{if(topic===prefix+'command')commands.push(JSON.parse(data));});
        const sub=(client,topic)=>new Promise((resolve,reject)=>client.subscribe(topic,e=>e?reject(e):resolve()));
        await Promise.all([sub(ai,scanRequest),sub(device,prefix+'command')]);
        await sleep(850);
        const deviceId='esp32_door_01';
        const deviceSession='0123456789abcdef'.repeat(2);
        const boot=Date.now()-10000;
        const devicePacket=(topic,body)=>device.publish(prefix+topic,JSON.stringify({v:1,device_id:deviceId,session_id:deviceSession,...body}));
        const deviceState=(lock_state,source)=>devicePacket('telemetry',{door_state:'closed',lock_state,actuator_target:lock_state,source,uptime_ms:Date.now()-boot});
        devicePacket('availability',{online:true});
        deviceState('locked','heartbeat');
        const frame=(seq,scan_id)=>ai.publish(privateFace,JSON.stringify({
            type:'face_event',source:'esp32_camera',camera_id:'ov3660',session_id:'be5d121aa39d4bb099f667042dcbeb5f',
            frame_seq:seq,result:'RECOGNIZED',person_id:'user01',distance:42,threshold:65,face_count:1,door_action:'NONE',
            timestamp:new Date().toISOString(),...(scan_id?{scan_id}:{})
        }));
        for(const seq of [1,2,3])frame(seq);
        await sleep(350);
        assert.equal(commands.length,0,'continuous face events cannot actuate outside a button session');
        const port=await randomPort();
        const chrome=spawn(chromeExe,['--headless','--no-first-run','--no-default-browser-check','--disable-extensions','--remote-debugging-port='+port,'--user-data-dir='+path.join(temp,'chrome'),'http://127.0.0.1:'+dashboardPort+'/dashboard/camera'],{windowsHide:true,stdio:'ignore'});
        shutdown.push(()=>chrome.kill());
        let url;
        await until(async ()=>{
            const targets=await (await fetch('http://127.0.0.1:'+port+'/json/list',{signal:AbortSignal.timeout(2000)})).json();
            url=targets.find(n=>n.type==='page')?.webSocketDebuggerUrl;
            return url;
        },'Chrome devtools');
        cdp=await openCdp(url);
        const evaluate=async expression=>{
            const r=await cdp.call('Runtime.evaluate',{expression,returnByValue:true});
            if(r.exceptionDetails)throw Error(r.exceptionDetails.text);
            return r.result.value;
        };
        const btn=label=>"Array.from(document.querySelectorAll('button')).find(e=>e.textContent.trim()==="+JSON.stringify(label)+")";
        const show=text=>until(()=>evaluate("document.body?.innerText.includes("+JSON.stringify(text)+")"),text);
        const click=async label=>{
            await until(()=>evaluate("Boolean(("+btn(label)+") && !("+btn(label)+").disabled)"),'button '+label);
            await evaluate("("+btn(label)+").click()");
        };
        await until(()=>evaluate("Boolean("+btn('Nhận diện gương mặt')+")"),'Camera face recognition button');
        assert.equal(requests.length,0,'opening the Camera does not start detection');
        await click('Nhận diện gương mặt');
        await until(()=>requests.length===1,'one MQTT scan request');
        const scan=requests[0];
        assert.equal(scan.type,'face_scan_request');
        assert.equal(scan.camera_id,'ov3660');
        const status=(status,scan_id=scan.scan_id)=>ai.publish(scanStatus,JSON.stringify({
            type:'face_scan_status',camera_id:'ov3660',scan_id,status,...(status==='RECOGNIZED'?{person_id:'user01'}:{}),timestamp:new Date().toISOString()
        }));
        status('STARTED');
        await show('Đang quét gương mặt');
        for(const seq of [4,5,6])frame(seq,'f'.repeat(24));
        await sleep(300);
        assert.equal(commands.length,0,'a different scan id is denied');
        for(const seq of [7,8,9]){frame(seq,scan.scan_id);await sleep(60);}
        status('RECOGNIZED');
        await until(()=>commands.length===1,'one serialized UNLOCK');
        assert.equal(commands[0].command,'UNLOCK');
        assert.equal(commands[0].v,1);
        assert.equal(commands[0].source,'face');
        assert.equal(commands[0].session_id,deviceSession);
        assert.match(commands[0].request_id,/^[0-9a-f]{24,32}$/);
        assert.equal(await evaluate("document.body.innerText.includes('Đã thực thi lệnh mở khóa')"),false,'no unlock claim before ESP32 response');
        deviceState('unlocked','face');
        await sleep(250);
        assert.equal(await evaluate("document.body.innerText.includes('Đã thực thi lệnh mở khóa')"),false,'telemetry is not a correlated ACK');
        const ack={command:'UNLOCK',source:'face',status:'EXECUTED',reason:'ok',door_state:'closed',lock_state:'unlocked',actuator_target:'unlocked',uptime_ms:Date.now()-boot};
        devicePacket('ack',{...ack,request_id:'e'.repeat(24)});
        await sleep(250);
        assert.equal(await evaluate("document.body.innerText.includes('Đã thực thi lệnh mở khóa')"),false,'wrong ACK correlation must be refused');
        devicePacket('ack',{...ack,request_id:commands[0].request_id});
        await show('Đã thực thi lệnh mở khóa');
        await click('Nhận diện gương mặt');
        await until(()=>requests.length===2,'next explicit scan');
        await click('Hủy');
        await until(()=>requests.some(x=>x.type==='face_scan_cancel'),'web cancellation');
        assert.equal(commands.length,1);
        console.log('PASS: isolated Chrome Node-RED: Camera click, freshness, authenticated MQTT command, wrong-ACK denial, matching ACK, cancel');
    }catch(e){
        console.error(runtimeLog.slice(-4500));
        throw e;
    }finally{
        cdp?.close();
        while(shutdown.length)shutdown.pop()();
        secure.close();
    }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
