<template>
  <div class="sl23">
    <div class="sl23-head">
      <div>
        <p class="sl23-eyebrow">NHÓM 23 / VẬT LÝ CHO CNTT</p>
        <h1>Smart Lock <span>Local</span></h1>
        <p>{{ isReal ? 'ESP32 thật · esp32_door_01 · Node-RED Dashboard 2.0' : 'ESP32 · Wokwi VS Code · Node-RED Dashboard 2.0' }}</p>
      </div>
      <span class="sl23-pill" :class="online ? 'sl23-green' : 'sl23-red'">{{ online ? (isReal ? '● ESP32 THẬT ONLINE' : '● ESP32 WOKWI ONLINE') : (isReal ? '● ESP32 THẬT OFFLINE / CHƯA XÁC NHẬN' : '● ESP32 WOKWI OFFLINE / CHƯA XÁC NHẬN') }}</span>
    </div>

    <div class="sl23-metrics">
      <div class="sl23-card">
        <span class="sl23-k">TRẠNG THÁI CỬA · REED</span>
        <strong>{{ snapshot.door === 'CLOSED' ? 'ĐÃ ĐÓNG' : snapshot.door === 'OPEN' ? 'ĐANG MỞ' : 'CHƯA RÕ' }}</strong>
        <small>{{ snapshot.door || 'UNKNOWN' }} · Cảm biến cửa</small>
      </div>
      <div class="sl23-card">
        <span class="sl23-k">SERVO · GÓC MỤC TIÊU</span>
        <strong>{{ snapshot.servoTarget == null ? '—' : snapshot.servoTarget + '°' }}</strong>
        <small>Chưa đo góc thực tế</small>
      </div>
      <div class="sl23-card">
        <span class="sl23-k">CHỐT KHÓA · PHẢN HỒI</span>
        <strong>{{ snapshot.bolt || 'UNKNOWN' }}</strong>
        <small>Reed không xác nhận vị trí chốt</small>
      </div>
      <div class="sl23-card">
        <span class="sl23-k">HEARTBEAT / KẾT NỐI</span>
        <strong>{{ online ? (isReal ? 'TELEMETRY LIVE' : 'ALIVE') : 'CHỜ TÍN HIỆU' }}</strong>
        <small>Watchdog: 60 giây</small>
      </div>
    </div>

    <div class="sl23-bottom">
      <section class="sl23-panel">
        <div class="sl23-section-head"><h2>Điều khiển khóa</h2><span>{{ isReal ? 'MQTT · esp32_door_01/command' : 'MQTT · request_id' }}</span></div>
        <div class="sl23-actions">
          <button type="button" class="sl23-btn sl23-unlock" :disabled="!online || !!snapshot.pending || (isReal && snapshot.door !== 'CLOSED')" @click="command('UNLOCK')">🔓 MỞ KHÓA · UNLOCK</button>
          <button type="button" class="sl23-btn sl23-lock" :disabled="!online || !!snapshot.pending || snapshot.door !== 'CLOSED'" @click="command('LOCK')">🔒 KHÓA CỬA · LOCK</button>
        </div>
        <p class="sl23-help">{{ isReal ? 'Cả LOCK và UNLOCK chỉ khả dụng khi Reed xác nhận cửa CLOSED. Kết quả đối chiếu qua telemetry/event trong 8 giây.' : 'LOCK chỉ khả dụng khi Reed xác nhận cửa CLOSED. Mọi lệnh sẽ được ghép ACK trong 8 giây.' }}</p>
        <div class="sl23-result">
          <span>PHẢN HỒI GẦN NHẤT</span>
          <strong>{{ snapshot.lastResult || 'Chưa có lệnh' }}</strong>
          <small v-if="snapshot.pending">Đang xử lý: {{ snapshot.pending.command }}{{ snapshot.pending.request_id ? ' / ' + snapshot.pending.request_id : ' · chờ telemetry/event' }}</small>
          <small v-else>Không có yêu cầu đang chờ</small>
        </div>
      </section>
      <section class="sl23-panel">
        <div class="sl23-section-head"><h2>Nhật ký hoạt động</h2><span>30 sự kiện trong RAM</span></div>
        <div class="sl23-logs" v-if="snapshot.logs && snapshot.logs.length">
          <div class="sl23-log" v-for="(e, idx) in snapshot.logs" :key="idx"><time>{{e.time}}</time><span>{{e.message}}</span></div>
        </div>
        <div class="sl23-empty" v-else>{{ isReal ? 'Chưa có sự kiện. Hãy cấp nguồn ESP32 thật và đợi telemetry.' : 'Chưa có sự kiện. Hãy bật Wokwi và đợi heartbeat.' }}</div>
      </section>
    </div>
    <p class="sl23-footer">{{ isReal ? '⚠ Đang chọn chế độ ESP32 thật (esp32_door_01). MQTT broker công khai không bảo mật cho khóa cửa thật.' : '⚠ Chỉ dùng để thử nghiệm Wokwi/servo rời trên bàn. MQTT broker công khai không bảo mật cho khóa cửa thật.' }}</p>
  </div>
</template>
<script>
export default {
  data() {
    return {snapshot:{ deviceMode:'wokwi', online:false, door:'UNKNOWN', servoTarget:null, bolt:'UNKNOWN', pending:null, logs:[],lastResult:'Đang chờ dữ liệu' }};
  },
  computed: {
    online() { return this.snapshot?.online === true; },
    isReal() { return this.snapshot?.deviceMode === 'real'; }
  },
  watch: {
    msg: {
      handler(value) {
        if (value && value.payload && value.payload.kind === 'snapshot' && value.payload.state) {
          this.snapshot = value.payload.state;
        }
      }, immediate:true
    }
  },
  methods: {
    command(cmd) {
      if (!this.online || this.snapshot.pending) return;
      if (this.isReal && this.snapshot.door !== 'CLOSED') return;
      if (!this.isReal && cmd === 'LOCK' && this.snapshot.door !== 'CLOSED') return;
      const target = this.isReal ? 'ESP32 thật (esp32_door_01)' : 'ESP32 mô phỏng (Wokwi)';
      if (window.confirm('Gửi lệnh ' + cmd + ' tới ' + target + '?')) {
        this.send({payload:{action:'command',command:cmd}});
      }
    }
  }
}
</script>
<style>
.sl23 { font-family: Inter, Roboto, Arial, sans-serif; color:#e7edf7; background:#0c1424; padding:22px; border-radius:18px; min-height:560px; box-sizing:border-box; }
.sl23 * { box-sizing:border-box; }
.sl23-head { display:flex; justify-content:space-between; align-items:center; gap:22px; flex-wrap:wrap; margin-bottom:22px; }
.sl23-eyebrow { font-size:11px!important; letter-spacing:.16em; color:#7ca9ee!important; font-weight:800; margin:0 0 7px!important; }
.sl23 h1 {font-size:30px!important; line-height:1.15!important; font-weight:850!important; margin:0 0 8px!important; color:#f3f7fe!important;}
.sl23 h1 span {color:#6da8ff;}
.sl23-head p:not(.sl23-eyebrow) {color:#98a9c1!important;font-size:13px!important;margin:0!important;}
.sl23-pill {display:inline-block; padding:10px 14px; border-radius:22px; font-size:11px; font-weight:800; letter-spacing:.03em; }
.sl23-green {background:#114b3b;color:#80f2b3;border:1px solid #206e53;}
.sl23-red {background:#522831;color:#ffc2c2;border:1px solid #8a3a4b;}
.sl23-metrics {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px;}
.sl23-card {border:1px solid #263b58;background:#162338;border-radius:12px;padding:20px 15px;min-height:145px;display:flex;flex-direction:column;justify-content:center;}
.sl23-k {font-size:10px;color:#8ea7c6;letter-spacing:.06em;font-weight:800;line-height:1.35;}
.sl23-card strong {font-size:23px;line-height:1.18;display:block;margin:13px 0 9px;color:#ecf4ff;overflow-wrap:anywhere;}
.sl23-card small,.sl23-result small {color:#96a9c6;font-size:11px;line-height:1.35;}
.sl23-bottom {display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.1fr);gap:16px;}
.sl23-panel {border:1px solid #263b58;background:#162338;border-radius:12px;padding:19px;min-width:0;}
.sl23-section-head {display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:17px;flex-wrap:wrap;}
.sl23 h2 {font-size:16px!important;color:#eff6ff!important;margin:0!important;font-weight:750!important;}
.sl23-section-head span {font-size:10px;color:#90a7c5;}
.sl23-actions {display:grid;grid-template-columns:1fr 1fr;gap:10px;}
.sl23-btn {font:700 12px Inter,Arial,sans-serif;cursor:pointer;padding:16px 10px;border-radius:9px;border:0;transition:opacity .2s;}
.sl23-btn:disabled {opacity:.38;cursor:not-allowed;}
.sl23-unlock {background:#247c64;color:white;}
.sl23-lock {background:#295aa9;color:#fff;}
.sl23-help {font-size:11px!important;color:#9db0cd!important;line-height:1.55;margin:13px 0 18px!important;}
.sl23-result {padding:14px;background:#0b182a;border:1px solid #2a3d57;border-radius:9px;display:flex;gap:8px;flex-direction:column;}
.sl23-result>span {font-size:10px;font-weight:800;color:#7ca8e0;}
.sl23-result strong {font-size:14px;overflow-wrap:anywhere;}
.sl23-logs {max-height:275px;overflow:auto;}
.sl23-log {padding:9px 0;border-bottom:1px solid #293951;display:flex;gap:12px;align-items:flex-start;font-size:12px;line-height:1.45;}
.sl23-log time {color:#91a8c8;white-space:nowrap;font-size:11px;}
.sl23-log span {color:#e3ebf9;overflow-wrap:anywhere;}
.sl23-empty {padding:25px;text-align:center;color:#94a7c5;font-size:12px;}
.sl23-footer {font-size:11px!important;color:#b9c5d8!important;margin:18px 0 0!important;line-height:1.5;}
@media(max-width:980px){.sl23-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.sl23-bottom{grid-template-columns:1fr}}
@media(max-width:520px){.sl23{padding:13px}.sl23-metrics{gap:8px}.sl23-card{min-height:120px;padding:12px}.sl23-card strong{font-size:18px}.sl23-actions{grid-template-columns:1fr}.sl23 h1{font-size:25px!important}}
</style>
