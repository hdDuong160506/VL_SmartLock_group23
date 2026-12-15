const ok=Number(msg.statusCode)===200&&Array.isArray(msg.payload);
if(!ok){node.warn('History HTTP '+Number(msg.statusCode||0));return {payload:{kind:'history',rows:[],error:'Không tải được lịch sử (HTTP '+Number(msg.statusCode||0)+').'}};}
const rows=msg.payload.slice(0,50).map(x=>({
 time:typeof x.received_at==='string'?x.received_at:'',
 event:typeof x.event_type==='string'?x.event_type:'',
 severity:typeof x.severity==='string'?x.severity:'info',
 device:typeof x.device_id==='string'?x.device_id:'',
 detail:typeof x.detail==='string'?x.detail.slice(0,120):'',
 uid_last4:typeof x.uid==='string'?('****'+x.uid.slice(-4)):'',
 door:typeof x.door_state==='string'?x.door_state:'',
 image:typeof x.image_path==='string'&&x.image_path.length>0?'Có ảnh riêng tư':''
}));
return {payload:{kind:'history',rows,error:''}};
