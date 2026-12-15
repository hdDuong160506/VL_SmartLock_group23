const s = {
  protocolVersion: 1,
  deviceId: "esp32_door_01",
  deviceMode: "real",
  online: false,
  availability: "UNKNOWN",
  brokerOnline: false,
  telemetryReady: false,
  sessionId: null,
  lastHeartbeatTs: null,
  lastTelemetryTs: null,
  lastTelemetryUptimeMs: null,
  lastTelemetrySource: null,
  door: "UNKNOWN",
  actuatorTarget: "UNKNOWN",
  lockState: "UNKNOWN",
  servoMeasured: "NOT_MEASURED",
  bolt: "UNKNOWN",
  pending: null,
  lastCommand: null,
  lastAck: null,
  lastAcceptedCommandAt: null,
  lastResult: "Chưa kết nối ESP32 (esp32_door_01)",
  lastRoundtrip: null,
  updatedAt: null,
  logs: []
};
flow.set('sl23_dashboard_state', s);
msg.payload = { kind: 'snapshot', state: s };
return msg;
