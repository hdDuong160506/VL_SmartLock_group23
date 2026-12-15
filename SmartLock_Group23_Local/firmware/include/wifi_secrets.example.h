#ifndef WIFI_SECRETS_H
#define WIFI_SECRETS_H

// Copy this file to firmware/include/wifi_secrets.h and fill in local credentials.
// firmware/include/wifi_secrets.h is ignored by Git and must never be committed.
// Default builds succeed without wifi_secrets.h and stay offline rather than
// connecting to any public or default MQTT broker.

#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif

#ifndef WIFI_PASSWORD
#define WIFI_PASSWORD ""
#endif

// Explicit private RFC1918 IPv4 broker host only (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16).
#ifndef SMARTLOCK_MQTT_HOST
#define SMARTLOCK_MQTT_HOST ""
#endif

#ifndef SMARTLOCK_MQTT_PORT
#define SMARTLOCK_MQTT_PORT 1883
#endif

// Required non-empty MQTT credentials for authenticated broker connection.
#ifndef SMARTLOCK_MQTT_USER
#define SMARTLOCK_MQTT_USER ""
#endif

#ifndef SMARTLOCK_MQTT_PASSWORD
#define SMARTLOCK_MQTT_PASSWORD ""
#endif

#endif  // WIFI_SECRETS_H
