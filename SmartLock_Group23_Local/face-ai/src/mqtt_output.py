"""Public face_event sanitization and non-retained MQTT publishing (Paho v2)."""

from __future__ import annotations

import ipaddress
import json
import math
import os
from pathlib import Path
import ssl
import sys
import threading
import time
from typing import Any, Mapping, Optional, Tuple, Union
import uuid

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover - guarded for minimal test environments
    mqtt = None  # type: ignore[assignment]

import enrollment
import recognition

DEFAULT_BROKER = "test.mosquitto.org"
DEFAULT_PORT = 1883
DEFAULT_TOPIC = "smartlock/group23/duong2026/demo/face_event"
TRUSTED_TOPIC = "smartlock/group23/private/face_event"
DEFAULT_HEARTBEAT_INTERVAL = 5.0
DEFAULT_WARN_INTERVAL = 10.0

ENV_TRUSTED_MQTT_USER = "SMARTLOCK_FACE_MQTT_USER"
ENV_TRUSTED_MQTT_PASSWORD = "SMARTLOCK_FACE_MQTT_PASSWORD"
ENV_TRUSTED_MQTT_CA_FILE = "SMARTLOCK_FACE_MQTT_CA_FILE"

_ALLOWED_TRUSTED_BROKER_IPV4_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("127.0.0.0/8"),
)

PUBLIC_EVENT_FIELDS = (
    "type",
    "timestamp",
    "source",
    "result",
    "person_id",
    "distance",
    "threshold",
    "face_count",
    "door_action",
)

ESP32_METADATA_FIELDS = (
    "camera_id",
    "session_id",
    "frame_seq",
)


def serialize_json(payload: Mapping[str, Any]) -> str:
    """Serialize payload as compact, finite UTF-8 JSON."""
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def public_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Return sanitized public contract fields, stripping local/sensitive data."""
    if not isinstance(event, Mapping):
        raise ValueError("Event must be a mapping")

    event_type = event.get("type", "face_event")
    if event_type != "face_event":
        raise ValueError(f"Event type must be 'face_event', got: {event_type!r}")

    timestamp = event.get("timestamp")
    if timestamp is None:
        timestamp = recognition.utc_now_iso()
    elif not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("Event timestamp must be a non-empty ISO 8601 string")

    source = recognition.validate_source(event.get("source"))

    result = event.get("result")
    if not isinstance(result, str) or result not in recognition.VALID_STATUSES:
        raise ValueError(f"Invalid result: {result!r}")

    if result == recognition.STATUS_RECOGNIZED:
        person_id: Optional[str] = enrollment.validate_person_id(event.get("person_id"))
    else:
        person_id = None

    raw_distance = event.get("distance")
    if raw_distance is None:
        distance: Optional[float] = None
    else:
        if isinstance(raw_distance, bool) or not isinstance(raw_distance, (int, float)):
            raise ValueError(f"Distance must be a finite non-negative number or None, got: {raw_distance!r}")
        dist_val = float(raw_distance)
        if not math.isfinite(dist_val) or dist_val < 0.0:
            raise ValueError(f"Distance must be a finite non-negative number or None, got: {raw_distance!r}")
        distance = dist_val

    threshold = recognition.validate_threshold(event.get("threshold"))

    raw_face_count = event.get("face_count")
    if isinstance(raw_face_count, bool) or not isinstance(raw_face_count, int) or raw_face_count < 0:
        raise ValueError(f"face_count must be a non-negative integer, got: {raw_face_count!r}")

    sanitized: dict[str, Any] = {
        "type": "face_event",
        "timestamp": timestamp,
        "source": source,
        "result": result,
        "person_id": person_id,
        "distance": distance,
        "threshold": threshold,
        "face_count": raw_face_count,
        "door_action": "NONE",
    }
    if source == recognition.SOURCE_ESP32_CAMERA:
        present_keys = [field for field in ESP32_METADATA_FIELDS if field in event]
        if not present_keys:
            if result != recognition.STATUS_ERROR:
                raise ValueError(
                    "esp32_camera events must include camera_id, session_id, and frame_seq "
                    "(omitted only for preflight ERROR)"
                )
        elif len(present_keys) != len(ESP32_METADATA_FIELDS):
            missing = [field for field in ESP32_METADATA_FIELDS if field not in event]
            raise ValueError(
                "esp32_camera events must include all of camera_id, session_id, and frame_seq "
                f"together; missing: {', '.join(missing)}"
            )
        else:
            sanitized["camera_id"] = recognition.validate_camera_id(event["camera_id"])
            sanitized["session_id"] = recognition.validate_session_id(event["session_id"])
            sanitized["frame_seq"] = recognition.validate_frame_seq(event["frame_seq"])
    # Ensure strict finite JSON serialization before returning.
    serialize_json(sanitized)
    return sanitized


def make_status_event(status: str) -> dict[str, str]:
    """Create a non-retained face_status ONLINE/OFFLINE heartbeat message."""
    if status not in ("ONLINE", "OFFLINE"):
        raise ValueError(f"face_status must be 'ONLINE' or 'OFFLINE', got: {status!r}")
    return {
        "type": "face_status",
        "status": status,
        "timestamp": recognition.utc_now_iso(),
    }


def synthetic_test_event(threshold: float = recognition.DEFAULT_THRESHOLD) -> dict[str, Any]:
    """Build a valid synthetic face_event for mqtt-test without touching real participant data."""
    valid_threshold = recognition.validate_threshold(threshold)
    return public_event(
        {
            "type": "face_event",
            "timestamp": recognition.utc_now_iso(),
            "source": "test",
            "result": recognition.STATUS_NO_FACE,
            "person_id": None,
            "distance": None,
            "threshold": valid_threshold,
            "face_count": 0,
            "door_action": "NONE",
        }
    )


def _validate_broker_and_port(broker: str, port: int) -> Tuple[str, int]:
    if not isinstance(broker, str) or not broker.strip():
        raise ValueError("MQTT broker host must be a non-empty string")
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError(f"MQTT port must be an integer between 1 and 65535, got: {port!r}")
    return broker.strip(), port


def _validate_topic(topic: str) -> str:
    if (
        not isinstance(topic, str)
        or not topic
        or topic != topic.strip()
        or any(ch in topic for ch in ("+", "#", "\0"))
        or any(ord(ch) <= 32 or ord(ch) == 127 for ch in topic)
    ):
        raise ValueError(f"MQTT topic must be a valid non-empty publish topic, got: {topic!r}")
    return topic


def validate_trusted_broker(broker: str) -> str:
    """Validate that broker is an explicit RFC1918 private-LAN or loopback IPv4 literal."""
    if not isinstance(broker, str) or not broker or broker != broker.strip():
        raise ValueError(
            "Trusted MQTT requires an explicit private-LAN or loopback IPv4 broker address"
        )
    try:
        ip = ipaddress.IPv4Address(broker)
    except ValueError as exc:
        raise ValueError(
            f"Trusted MQTT broker {broker!r} must be an explicit private-LAN or loopback IPv4 address"
        ) from exc
    if not any(ip in network for network in _ALLOWED_TRUSTED_BROKER_IPV4_NETWORKS):
        raise ValueError(
            f"Trusted MQTT broker {ip} must be an RFC1918 private-LAN or loopback IPv4 address"
        )
    return str(ip)


def load_trusted_mqtt_env(
    environ: Optional[Mapping[str, str]] = None,
) -> Tuple[str, str, Optional[str]]:
    """Read required trusted MQTT credentials and optional CA file path from environment."""
    env = os.environ if environ is None else environ
    raw_user = env.get(ENV_TRUSTED_MQTT_USER)
    raw_password = env.get(ENV_TRUSTED_MQTT_PASSWORD)
    if not isinstance(raw_user, str) or not raw_user.strip():
        raise ValueError(
            f"Trusted MQTT requires non-empty {ENV_TRUSTED_MQTT_USER} in environment"
        )
    if not isinstance(raw_password, str) or not raw_password.strip():
        raise ValueError(
            f"Trusted MQTT requires non-empty {ENV_TRUSTED_MQTT_PASSWORD} in environment"
        )
    raw_ca = env.get(ENV_TRUSTED_MQTT_CA_FILE)
    ca_file: Optional[str] = None
    if raw_ca is not None and raw_ca != "":
        if not isinstance(raw_ca, str) or not raw_ca.strip():
            raise ValueError(f"{ENV_TRUSTED_MQTT_CA_FILE} must be a valid file path")
        ca_path = Path(raw_ca.strip())
        if not ca_path.is_file():
            raise ValueError(f"{ENV_TRUSTED_MQTT_CA_FILE} not found: {ca_path}")
        ca_file = str(ca_path)
    return raw_user, raw_password, ca_file


class MqttPublisher:
    """Publish-only Paho MQTT v2 client restricted to a single SmartLock face_event topic."""

    def __init__(
        self,
        broker: str = DEFAULT_BROKER,
        port: int = DEFAULT_PORT,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        warn_interval: float = DEFAULT_WARN_INTERVAL,
        topic: str = DEFAULT_TOPIC,
        username: Optional[str] = None,
        password: Optional[str] = None,
        ca_file: Optional[Union[str, os.PathLike[str]]] = None,
    ) -> None:
        if mqtt is None:
            raise RuntimeError("paho-mqtt>=2.1,<3 is required for MQTT publishing")

        self.broker, self.port = _validate_broker_and_port(broker, port)
        self.topic = _validate_topic(topic)
        self.heartbeat_interval = max(1.0, float(heartbeat_interval))
        self.warn_interval = max(1.0, float(warn_interval))

        if self.topic == TRUSTED_TOPIC:
            self.broker = validate_trusted_broker(broker)
            if not isinstance(username, str) or not username.strip():
                raise ValueError(
                    "Trusted MQTT requires both a non-empty username and password"
                )
            if not isinstance(password, str) or not password.strip():
                raise ValueError(
                    "Trusted MQTT requires both a non-empty username and password"
                )
        else:
            if password is not None and username is None:
                raise ValueError("MQTT password requires a non-empty username")
            if username is not None:
                if not isinstance(username, str) or not username.strip():
                    raise ValueError("MQTT username must be a non-empty string")
                if password is not None and (not isinstance(password, str) or not password.strip()):
                    raise ValueError("MQTT password must be a non-empty string")

        ca_path: Optional[Path] = None
        if ca_file is not None:
            if isinstance(ca_file, os.PathLike):
                ca_str = os.fspath(ca_file)
            elif isinstance(ca_file, str):
                ca_str = ca_file
            else:
                raise ValueError("MQTT CA file path must be a non-empty string or path")
            if not isinstance(ca_str, str) or not ca_str.strip():
                raise ValueError("MQTT CA file path must be a non-empty string or path")
            ca_path = Path(ca_str.strip())
            if not ca_path.is_file():
                raise ValueError(f"MQTT CA file not found: {ca_path}")

        self.tls_enabled = ca_path is not None
        self._connected = threading.Event()
        self._last_warn_monotonic = 0.0
        self._last_heartbeat_monotonic = 0.0
        self._started = False
        self._closed = False

        client_id = f"smartlock-face-ai-{uuid.uuid4().hex[:10]}"
        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        if username is not None:
            self._client.username_pw_set(username, password)
        if ca_path is not None:
            self._client.tls_set(
                ca_certs=str(ca_path),
                cert_reqs=ssl.CERT_REQUIRED,
                tls_version=ssl.PROTOCOL_TLS_CLIENT,
            )
            if hasattr(self._client, "tls_insecure_set"):
                self._client.tls_insecure_set(False)
        self._client.reconnect_delay_set(min_delay=1, max_delay=15)
        self._client.will_set(
            self.topic,
            payload=serialize_json(make_status_event("OFFLINE")),
            qos=0,
            retain=False,
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect

    @property
    def is_connected(self) -> bool:
        """Return whether the MQTT client currently has an active broker connection."""
        return self._connected.is_set()

    def _warn_throttled(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_warn_monotonic >= self.warn_interval:
            self._last_warn_monotonic = now
            print(f"[mqtt] Warning: {message}", file=sys.stderr, flush=True)

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        is_failure = getattr(reason_code, "is_failure", reason_code != 0)
        if not is_failure:
            self._connected.set()
        else:
            self._connected.clear()
            self._warn_throttled(f"MQTT connection refused ({reason_code})")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        self._connected.clear()
        if not self._closed:
            is_failure = getattr(reason_code, "is_failure", reason_code != 0)
            if is_failure:
                self._warn_throttled(f"MQTT disconnected ({reason_code}); will retry in background")

    def start(self, connect_timeout: float = 2.0) -> bool:
        """Start the background MQTT network loop with bounded optional wait."""
        if self._started:
            return self._connected.is_set()
        try:
            self._client.connect_async(self.broker, self.port, keepalive=30)
            self._client.loop_start()
            self._started = True
        except Exception as exc:
            self._warn_throttled(f"Failed to start MQTT client for {self.broker}:{self.port}: {exc}")
            return False

        if connect_timeout > 0:
            self._connected.wait(timeout=connect_timeout)
        if not self._connected.is_set():
            self._warn_throttled(
                f"MQTT broker {self.broker}:{self.port} unavailable; continuing locally"
            )
            return False
        return True

    def _publish_payload(self, payload_str: str, wait_timeout: float = 0.0) -> bool:
        if not self._started or self._closed:
            return False
        try:
            info = self._client.publish(self.topic, payload=payload_str, qos=0, retain=False)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                self._warn_throttled(f"MQTT publish failed (rc={info.rc})")
                return False
            if wait_timeout > 0:
                info.wait_for_publish(timeout=wait_timeout)
                if not info.is_published():
                    self._warn_throttled("MQTT publish timed out before confirmation")
                    return False
            return True
        except Exception as exc:
            self._warn_throttled(f"MQTT publish error: {exc}")
            return False

    def publish_event(self, event: Mapping[str, Any], wait_timeout: float = 0.0) -> bool:
        """Sanitize via public_event and publish non-retained JSON to the face_event topic."""
        clean = public_event(event)
        return self._publish_payload(serialize_json(clean), wait_timeout=wait_timeout)

    def publish_status(self, status: str, wait_timeout: float = 0.0) -> bool:
        """Publish a non-retained face_status ONLINE/OFFLINE payload to the face_event topic."""
        payload = serialize_json(make_status_event(status))
        ok = self._publish_payload(payload, wait_timeout=wait_timeout)
        if ok and status == "ONLINE":
            self._last_heartbeat_monotonic = time.monotonic()
        return ok

    def maybe_heartbeat(self, now: Optional[float] = None) -> bool:
        """Send a fresh ONLINE status heartbeat when heartbeat_interval has elapsed."""
        current = time.monotonic() if now is None else now
        if not self._connected.is_set():
            return False
        if self._last_heartbeat_monotonic == 0.0 or (
            current - self._last_heartbeat_monotonic >= self.heartbeat_interval
        ):
            return self.publish_status("ONLINE", wait_timeout=0.0)
        return False

    def close(self, send_offline: bool = True, wait_timeout: float = 1.0) -> None:
        """Send optional non-retained OFFLINE status, disconnect, and stop background loop."""
        if self._closed:
            return
        if send_offline and self._started and self._connected.is_set():
            self.publish_status("OFFLINE", wait_timeout=wait_timeout)
        self._closed = True
        if self._started:
            try:
                self._client.disconnect()
            except Exception:
                pass
            try:
                self._client.loop_stop()
            except Exception:
                pass
            self._started = False


def run_mqtt_test(
    broker: str = DEFAULT_BROKER,
    port: int = DEFAULT_PORT,
    dry_run: bool = False,
    timeout: float = 5.0,
) -> Tuple[bool, dict[str, Any]]:
    """Run a bounded MQTT smoke test or a network-free dry run."""
    _validate_broker_and_port(broker, port)
    event = synthetic_test_event()
    if dry_run:
        return True, event

    bounded_timeout = max(0.5, float(timeout))
    publisher = MqttPublisher(broker=broker, port=port, warn_interval=0.0)
    try:
        connected = publisher.start(connect_timeout=bounded_timeout)
        if not connected:
            return False, event
        publisher.publish_status("ONLINE", wait_timeout=min(2.0, bounded_timeout))
        published = publisher.publish_event(event, wait_timeout=bounded_timeout)
        return published, event
    finally:
        publisher.close(send_offline=True, wait_timeout=min(1.0, bounded_timeout))

