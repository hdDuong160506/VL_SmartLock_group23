const rawMode = (typeof env !== 'undefined' && env && typeof env.get === 'function')
  ? env.get('SMARTLOCK_DEVICE')
  : undefined;
const deviceMode = rawMode === 'real' ? 'real' : 'wokwi';
const s = {
  deviceMode: deviceMode,
  online: false, availability: "UNKNOWN", lastHeartbeatTs: null,
  door: "UNKNOWN", servoTarget: null, servoMeasured: "NOT_MEASURED",
  bolt: "UNKNOWN", pending: null, lastResult: "Sẵn sàng kiểm tra kết nối",
  lastRoundtrip: null, updatedAt: null, logs: []
};
// Tab mới: bộ nhớ riêng, không sửa flow W05 cũ.
flow.set('sl23_dashboard_state', s);
msg.payload = { kind: 'snapshot', state: s };
return msg;
