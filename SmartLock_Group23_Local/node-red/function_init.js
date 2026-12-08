const now = Date.now();
const s = {
  online: false, availability: "UNKNOWN", lastHeartbeatTs: null,
  door: "UNKNOWN", servoTarget: null, servoMeasured: "NOT_MEASURED",
  bolt: "UNKNOWN", pending: null, lastResult: "Sẵn sàng kiểm tra kết nối",
  lastRoundtrip: null, updatedAt: null, logs: []
};
// Tab mới: bộ nhớ riêng, không sửa flow W05 cũ.
flow.set('sl23_dashboard_state', s);
msg.payload = { kind: 'snapshot', state: s };
return msg;
