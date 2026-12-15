const status=Number(msg.statusCode||0);
if(status!==200&&status!==201){node.warn('Supabase Storage upload failed HTTP '+status);return null;}
const r=msg._sb&&msg._sb.record;
const path=msg._sb&&msg._sb.image_path;
if(!r||!path)return null;
const url=String(env.get('SMARTLOCK_SUPABASE_URL')||'').trim().replace(/\/$/,'');
const key=String(env.get('SMARTLOCK_SUPABASE_SECRET_KEY')||'').trim();
if(!/^https:\/\/[a-z0-9-]+\.supabase\.co$/.test(url)||!/^sb_secret_[\w-]{12,}$/.test(key))return null;
msg.url=url+'/rest/v1/access_logs?on_conflict=event_key';msg.method='POST';
msg.headers={apikey:key,'Content-Type':'application/json','Prefer':'resolution=merge-duplicates,return=minimal'};
msg.payload=JSON.stringify({...r,image_path:path});return msg;
