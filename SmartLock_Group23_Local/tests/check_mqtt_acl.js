
const fs=require('node:fs/promises');
const path=require('node:path');
const net=require('node:net');
const {mkdtemp}=fs;
const {tmpdir}=require('node:os');
const {spawn,spawnSync}=require('node:child_process');
const assert=require('node:assert/strict');
const root=process.argv[2]||process.cwd();
const install=path.join(process.env.ProgramFiles,'mosquitto');
const nodeRed=path.join(process.env.APPDATA,'npm','node_modules','node-red');
const mqtt=require(path.join(nodeRed,'node_modules','mqtt'));
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const start='smartlock/hoc_duong/esp32_door_01/';
const w12='smartlock/group23/private/';
async function main(){
 const work=await mkdtemp(path.join(tmpdir(),'smartlock-acl-check-'));
 const acl=path.join(work,'acl');
 const passwd=path.join(work,'passwd');
 const conf=path.join(work,'mosquitto.conf');
 const users=['face_ai_ov3660','nodered_lock','esp32_door_01'];
 await fs.copyFile(path.join(root,'config','mqtt.acl.example'),acl);
 await fs.writeFile(passwd,users.map(u=>u+':'+u+'-fixture').join('\n')+'\n');
 const hash=spawnSync(path.join(install,'mosquitto_passwd.exe'),['-U',passwd],{windowsHide:true,stdio:'ignore'});
 assert.equal(hash.status,0,'temporary fixture users must be hashed');
 const socket=net.createServer();
 await new Promise((resolve,reject)=>socket.once('error',reject).listen(0,'127.0.0.1',resolve));
 const port=socket.address().port;
 await new Promise(resolve=>socket.close(resolve));
 await fs.writeFile(conf,['listener '+port+' 127.0.0.1','allow_anonymous false','password_file '+passwd.replaceAll('\\','/'),'acl_file '+acl.replaceAll('\\','/'),'persistence false'].join('\n')+'\n');
 const broker=spawn(path.join(install,'mosquitto.exe'),['-c',conf],{windowsHide:true});
 const clients=[];
 let err='';
 broker.stderr.on('data',d=>err+=d);
 const connect=user=>new Promise((resolve,reject)=>{
    const c=mqtt.connect('mqtt://127.0.0.1:'+port,{protocolVersion:5,reconnectPeriod:0,connectTimeout:1800,...(user?{username:user,password:user+'-fixture'}:{})});
    clients.push(c);
    c.once('connect',()=>resolve(c));
    c.on('error',reject);
 });
 const publish=(client,topic,body='scope-check')=>new Promise((resolve,reject)=>{
    client.publish(topic,body,{qos:1},(error,packet)=>{
        if(error&&(!packet||packet.reasonCode===undefined)) {
            if([128,135].includes(Number(error.code)))resolve(Number(error.code));
            else reject(error);
        }else resolve(packet?.reasonCode||0);
    });
 });
 const listen=(client,topic)=>new Promise((resolve,reject)=>client.subscribe(topic,{qos:0},err=>err?reject(err):resolve()));
 try{
  await wait(450);
  if(broker.exitCode!==null)throw Error('Isolated broker did not start');
  await assert.rejects(connect(null));
  const [ai,nr,device]=await Promise.all(users.map(connect));
  const command=[];
  device.on('message',(topic,value)=>{if(topic===start+'command')command.push(value.toString());});
  await listen(device,start+'command');
  assert.ok(await publish(ai,start+'command','denied')>=128);
  assert.ok(await publish(device,w12+'face_event','denied')>=128);
  assert.ok(await publish(nr,w12+'face_event','denied')>=128);
  assert.equal(await publish(ai,w12+'face_event'),0);
  assert.equal(await publish(device,start+'telemetry'),0);
  assert.equal(await publish(nr,w12+'face_scan/request'),0);
  assert.equal(await publish(nr,start+'command','authorized-fixture'),0);
  await wait(250);
  assert.deepEqual(command,['authorized-fixture']);
  console.log('PASS: real isolated Mosquitto, explicit credentials, no anonymous login, AI cannot publish door command and only Node-RED command reached the dummy device');
 }catch(e){
   if(err)console.error(err.slice(-2500));
   throw e;
 }finally{
   clients.forEach(c=>c.end(true));
   broker.kill();
 }
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
