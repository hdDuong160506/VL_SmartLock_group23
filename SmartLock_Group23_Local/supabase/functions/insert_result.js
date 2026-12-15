// Never output msg.headers or request body (secret key).
const status=Number(msg.statusCode||0);
if(status===201||status===204||status===200){node.status({fill:'green',shape:'dot',text:'Đã ghi/đã có sự kiện'});return {payload:{ok:true,status,event_key:msg._sb&&msg._sb.record&&msg._sb.record.event_key}};}
node.status({fill:'red',shape:'ring',text:'Ghi Supabase lỗi HTTP '+status});
node.warn('Supabase insert failed HTTP '+status+' (không hiện key)');
return {payload:{ok:false,status,event_key:msg._sb&&msg._sb.record&&msg._sb.record.event_key}};
