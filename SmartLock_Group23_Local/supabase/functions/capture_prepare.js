// Optional: capture still image ONLY on critical door events, not face images.
const enabled=env.get('SMARTLOCK_SUPABASE_STORAGE_ENABLED');
if(enabled!==true&&enabled!=='true')return null;
const r=msg._sb&&msg._sb.record;
if(!r||!['forced_entry','tamper_vibration'].includes(r.event_type))return null;
const target=String(env.get('SMARTLOCK_CAMERA_CAPTURE_URL')||'').trim();
const match=/^http:\/\/(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?\/capture$/.exec(target);
if(!match){node.warn('Camera capture URL phải là http://IP_LAN/capture');return null;}
const p=match[1].split('.').map(Number);
if(p.some(x=>!Number.isInteger(x)||x<0||x>255))return null;
const privateIp=p[0]===10||(p[0]===172&&p[1]>=16&&p[1]<=31)||(p[0]===192&&p[1]===168);
if(!privateIp){node.warn('Camera chỉ nhận IPv4 LAN riêng');return null;}
if(match[2]&&(Number(match[2])<1||Number(match[2])>65535))return null;
const day=new Date().toISOString().slice(0,10);
const path='events/'+r.device_id+'/'+day+'/'+r.event_key+'.jpg';
msg._sb.image_path=path;msg.method='GET';msg.url=target;msg.payload='';msg.headers={Accept:'image/jpeg'};
return msg;
