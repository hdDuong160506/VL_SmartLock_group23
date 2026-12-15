const url=String(env.get('SMARTLOCK_SUPABASE_URL')||'').trim().replace(/\/$/,'');
const key=String(env.get('SMARTLOCK_SUPABASE_SECRET_KEY')||'').trim();
const enabled=env.get('SMARTLOCK_SUPABASE_ENABLED');
if(!msg.payload||msg.payload.action!=='refresh')return null;
if((enabled!==true&&enabled!=='true')||!/^https:\/\/[a-z0-9-]+\.supabase\.co$/.test(url)||!/^sb_secret_[\w-]{12,}$/.test(key))return [null,{payload:{kind:'history',rows:[],error:'Chưa bật hoặc chưa cấu hình Supabase.'}}];
msg.method='GET';
msg.url=url+'/rest/v1/access_logs?select=received_at,event_type,severity,device_id,source,detail,uid,door_state,lock_state,image_path&order=received_at.desc&limit=50';
msg.headers={apikey:key,Accept:'application/json'};msg.payload='';return [msg,null];
