const body=msg.payload;
if(Number(msg.statusCode)!==200||!Buffer.isBuffer(body)||body.length<100||body.length>1572864||
 body[0]!==0xff||body[1]!==0xd8||body[body.length-2]!==0xff||body[body.length-1]!==0xd9){
 node.warn('ESP32-CAM không trả JPEG hợp lệ (<1.5MB)');return null;
}
const url=String(env.get('SMARTLOCK_SUPABASE_URL')||'').trim().replace(/\/$/,'');
const key=String(env.get('SMARTLOCK_SUPABASE_SECRET_KEY')||'').trim();
if(!/^https:\/\/[a-z0-9-]+\.supabase\.co$/.test(url)||!/^sb_secret_[\w-]{12,}$/.test(key))return null;
const path=msg._sb&&msg._sb.image_path;
if(!path||!/^events\/esp32_door_01\/\d{4}-\d{2}-\d{2}\/evt_[a-zA-Z0-9_-]+\.jpg$/.test(path))return null;
msg.method='POST';msg.url=url+'/storage/v1/object/smartlock-events/'+path;
msg.headers={apikey:key,'Content-Type':'image/jpeg','x-upsert':'false'};
return msg;
