const url=String(env.get('SMARTLOCK_SUPABASE_URL')||'').trim().replace(/\/$/,'');
const key=String(env.get('SMARTLOCK_SUPABASE_SECRET_KEY')||'').trim();
const r=msg._sb&&msg._sb.record;
if(!r||r.event_type!=='rfid_scan'||!r.uid)return null;
if(!/^https:\/\/[a-z0-9-]+\.supabase\.co$/.test(url)||!/^sb_secret_[\w-]{12,}$/.test(key))return null;
msg.method='GET';
msg.url=url+'/rest/v1/rfid_cards?uid=eq.'+encodeURIComponent(r.uid)+'&select=uid,enabled&limit=1';
msg.headers={apikey:key,Accept:'application/json'};
msg.payload='';return msg;
