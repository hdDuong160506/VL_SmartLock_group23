// PostgREST idempotent insert/upsert. Secret key remains only in server-side Node-RED memory.
const url=String(env.get('SMARTLOCK_SUPABASE_URL')||'').trim().replace(/\/$/,'');
const key=String(env.get('SMARTLOCK_SUPABASE_SECRET_KEY')||'').trim();
if(!/^https:\/\/[a-z0-9-]+\.supabase\.co$/.test(url)||!/^sb_secret_[\w-]{12,}$/.test(key)){
 node.status({fill:'red',shape:'ring',text:'Thiếu URL/secret key Supabase'});return null;
}
if(!msg._sb||!msg._sb.record||!msg._sb.record.event_key)return null;
msg.method='POST';msg.url=url+'/rest/v1/access_logs?on_conflict=event_key';
msg.headers={apikey:key,'Content-Type':'application/json','Prefer':'resolution=ignore-duplicates,return=minimal'};
msg.payload=JSON.stringify(msg._sb.record);
return msg;
