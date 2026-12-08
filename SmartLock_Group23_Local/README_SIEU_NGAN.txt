SMART LOCK ESP32 THAT (BENCH DEMO) - 6 BUOC
1. Dau chan ESP32 Dev Module: Servo=13, Buzzer=25, SW420=26, Reed=27, LED xanh=32, LED do=33, RFID SS=5 / RST=22 (SPI: SCK=18, MOSI=23, MISO=19).
2. Sao chep firmware/include/wifi_secrets.example.h -> firmware/include/wifi_secrets.h va dien WIFI_SSID/WIFI_PASSWORD (file nay duoc .gitignore bo qua).
3. VS Code Open Folder -> SmartLock_Group23_Local/firmware (co platformio.ini).
4. PlatformIO Build & Upload len ESP32 Dev Module, mo Serial Monitor 115200 baud.
5. Node-RED http://127.0.0.1:1880 -> Import node-red/SmartLock_Dashboard2_Local.json -> Deploy.
6. Mo Dashboard: http://127.0.0.1:1880/smartlock-local/panel
Luu y: cau hinh repo dung broker cong khai test.mosquitto.org chi danh cho demo ban hoc (bench demo), khong dung cho khoa cua that.
