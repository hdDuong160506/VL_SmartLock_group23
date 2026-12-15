// Catch node receives the failed request, which may still carry API headers.
// Never forward or log raw msg: headers may contain a Supabase secret.
const source=msg.error&&msg.error.source&&msg.error.source.name||'HTTP node';
node.warn('Supabase request error at '+String(source).slice(0,80)+' (check HTTP node locally)');
return {payload:{ok:false,error:'Supabase HTTP request failed',source:String(source).slice(0,80)}};
