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
from typing import Any, Callable, Mapping, Optional, Tuple, Union
import uuid

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover - guarded for minimal test environments
    mqtt = None  # type: ignore[assignment]

import enrollment
import recognition

DEFAULT_BROKER = "127.0.0.1"
DEFAULT_PORT = 1883
DEFAULT_TOPIC = "smartlock/group23/test/face_event"
TRUSTED_TOPIC = "smartlock/group23/private/face_event"
TRUSTED_SCAN_REQUEST_TOPIC = "smartlock/group23/private/face_scan/request"
TRUSTED_SCAN_STATUS_TOPIC = "smartlock/group23/private/face_scan/status"
MAX_SCAN_COMMAND_BYTES = 2048
DEFAULT_HEARTBEAT_INTERVAL = 5.0
DEFAULT_WARN_INTERVAL = 10.0
DEFAULT_SUBSCRIBE_TIMEOUT = 2.0

_SCAN_SUB_IDLE = "idle"
_SCAN_SUB_PENDING = "pending"
_SCAN_SUB_ACKNOWLEDGED = "acknowledged"
_SCAN_SUB_FAILED = "failed"
_MAX_EARLY_SUBACKS = 16

SCAN_STATUS_STARTED = "STARTED"
SCAN_STATUS_RECOGNIZED = "RECOGNIZED"
SCAN_STATUS_TIMEOUT = "TIMEOUT"
SCAN_STATUS_CAMERA_ERROR = "CAMERA_ERROR"
SCAN_STATUS_CANCELLED = "CANCELLED"
SCAN_STATUS_MODEL_ERROR = "MODEL_ERROR"
VALID_SCAN_STATUSES = (
    SCAN_STATUS_STARTED,
    SCAN_STATUS_RECOGNIZED,
    SCAN_STATUS_TIMEOUT,
    SCAN_STATUS_CAMERA_ERROR,
    SCAN_STATUS_CANCELLED,
    SCAN_STATUS_MODEL_ERROR,
)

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
        if "scan_id" in event:
            sanitized["scan_id"] = recognition.validate_scan_id(event["scan_id"])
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


def make_scan_status_event(
    status: str,
    scan_id: str,
    camera_id: str,
    *,
    person_id: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> dict[str, Any]:
    """Create a sanitized non-retained face_scan_status payload for the private status topic."""
    if not isinstance(status, str) or status not in VALID_SCAN_STATUSES:
        raise ValueError(f"Invalid face_scan_status: {status!r}")
    valid_scan_id = recognition.validate_scan_id(scan_id)
    valid_camera_id = recognition.validate_camera_id(camera_id)
    if timestamp is None:
        ts = recognition.utc_now_iso()
    elif isinstance(timestamp, str) and timestamp.strip():
        ts = timestamp
    else:
        raise ValueError("face_scan_status timestamp must be a non-empty ISO 8601 string")

    payload: dict[str, Any] = {
        "type": "face_scan_status",
        "status": status,
        "scan_id": valid_scan_id,
        "camera_id": valid_camera_id,
        "timestamp": ts,
    }
    if person_id is not None:
        if status != SCAN_STATUS_RECOGNIZED:
            raise ValueError("person_id is only allowed for RECOGNIZED face_scan_status")
        payload["person_id"] = enrollment.validate_person_id(person_id)
    serialize_json(payload)
    return payload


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


def _is_suback_code_accepted(code: Any) -> bool:
    """Return True only for a valid SUBACK granted QoS / success code (< 0x80)."""
    if isinstance(code, bool):
        return False
    if isinstance(code, int):
        return 0 <= code < 0x80
    value = getattr(code, "value", None)
    if not isinstance(value, bool) and isinstance(value, int):
        if value < 0 or value >= 0x80:
            return False
        is_failure = getattr(code, "is_failure", None)
        if isinstance(is_failure, bool) and is_failure:
            return False
        return True
    is_failure = getattr(code, "is_failure", None)
    if isinstance(is_failure, bool):
        return not is_failure
    return False


def _is_suback_accepted(reason_code_list: Any) -> bool:
    """Return True when SUBACK contains one or more reason codes and all are accepted (< 0x80)."""
    if not isinstance(reason_code_list, (list, tuple)) or not reason_code_list:
        return False
    return all(_is_suback_code_accepted(code) for code in reason_code_list)


class MqttPublisher:
    """Paho MQTT v2 client for SmartLock face_event publishing and optional trusted scan commands."""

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
        scan_request_topic: Optional[str] = None,
        scan_request_handler: Optional[Callable[[bytes], None]] = None,
    ) -> None:
        if mqtt is None:
            raise RuntimeError("paho-mqtt>=2.1,<3 is required for MQTT publishing")

        self.broker, self.port = _validate_broker_and_port(broker, port)
        self.topic = _validate_topic(topic)
        self.heartbeat_interval = max(1.0, float(heartbeat_interval))
        self.warn_interval = max(1.0, float(warn_interval))
        self._is_trusted = self.topic == TRUSTED_TOPIC

        if self._is_trusted:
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

        self.scan_request_topic: Optional[str] = None
        self._scan_request_handler: Optional[Callable[[bytes], None]] = None
        if scan_request_topic is not None or scan_request_handler is not None:
            if not self._is_trusted:
                raise ValueError("Scan request subscription is only allowed in trusted MQTT mode")
            target_sub = TRUSTED_SCAN_REQUEST_TOPIC if scan_request_topic is None else scan_request_topic
            if target_sub != TRUSTED_SCAN_REQUEST_TOPIC:
                raise ValueError(
                    f"Scan request topic must be exact {TRUSTED_SCAN_REQUEST_TOPIC!r}, got: {target_sub!r}"
                )
            if not callable(scan_request_handler):
                raise ValueError("scan_request_handler must be callable")
            self.scan_request_topic = target_sub
            self._scan_request_handler = scan_request_handler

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
        self._sub_lock = threading.Lock()
        self._sub_cond = threading.Condition(self._sub_lock)
        self._scan_sub_state = _SCAN_SUB_IDLE
        self._pending_scan_sub_mid: Optional[int] = None
        self._scan_sub_in_flight = False
        self._scan_sub_generation = 0
        self._early_subacks: dict[int, Tuple[bool, Any]] = {}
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
        self._client.on_subscribe = self._on_subscribe
        if self.scan_request_topic is not None:
            self._client.on_message = self._on_message

    @property
    def is_connected(self) -> bool:
        """Return whether the MQTT client currently has an active broker connection."""
        return self._connected.is_set()

    @property
    def is_scan_subscribed(self) -> bool:
        """Return whether the private scan-request subscription is broker-acknowledged."""
        with self._sub_lock:
            return (
                not self._closed
                and self._connected.is_set()
                and self._scan_sub_state == _SCAN_SUB_ACKNOWLEDGED
            )

    def _warn_throttled(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_warn_monotonic >= self.warn_interval:
            self._last_warn_monotonic = now
            print(f"[mqtt] Warning: {message}", file=sys.stderr, flush=True)

    def _reset_scan_subscription_locked(self) -> None:
        self._scan_sub_generation += 1
        self._pending_scan_sub_mid = None
        self._scan_sub_in_flight = False
        self._scan_sub_state = _SCAN_SUB_IDLE
        self._early_subacks.clear()
        self._sub_cond.notify_all()

    def _subscribe_scan_topic(self, client: Any, sub_topic: str) -> bool:
        with self._sub_cond:
            if self._closed:
                return False
            self._scan_sub_generation += 1
            gen = self._scan_sub_generation
            self._pending_scan_sub_mid = None
            self._scan_sub_state = _SCAN_SUB_PENDING
            self._early_subacks.clear()
            self._scan_sub_in_flight = True

        try:
            res = client.subscribe(sub_topic, qos=0)
        except Exception as exc:
            with self._sub_cond:
                if gen == self._scan_sub_generation:
                    self._scan_sub_in_flight = False
                    self._pending_scan_sub_mid = None
                    self._early_subacks.clear()
                    self._scan_sub_state = _SCAN_SUB_FAILED
                    self._sub_cond.notify_all()
            self._warn_throttled(f"MQTT subscribe error for {sub_topic}: {exc}")
            return False

        if isinstance(res, tuple):
            rc = res[0] if len(res) >= 1 else None
            mid = res[1] if len(res) >= 2 else None
            has_mid_slot = len(res) >= 2
        else:
            rc = res
            mid = None
            has_mid_slot = False

        if rc is not None and rc != mqtt.MQTT_ERR_SUCCESS:
            with self._sub_cond:
                if gen == self._scan_sub_generation:
                    self._scan_sub_in_flight = False
                    self._pending_scan_sub_mid = None
                    self._early_subacks.clear()
                    self._scan_sub_state = _SCAN_SUB_FAILED
                    self._sub_cond.notify_all()
            self._warn_throttled(f"MQTT subscribe failed for {sub_topic} (rc={rc})")
            return False

        valid_mid = isinstance(mid, int) and not isinstance(mid, bool)
        if has_mid_slot and not valid_mid:
            with self._sub_cond:
                if gen == self._scan_sub_generation:
                    self._scan_sub_in_flight = False
                    self._pending_scan_sub_mid = None
                    self._early_subacks.clear()
                    self._scan_sub_state = _SCAN_SUB_FAILED
                    self._sub_cond.notify_all()
            self._warn_throttled(
                f"MQTT subscribe returned invalid message id for {sub_topic} (mid={mid!r})"
            )
            return False

        warn_msg: Optional[str] = None
        with self._sub_cond:
            if gen != self._scan_sub_generation or self._closed:
                return False
            self._scan_sub_in_flight = False
            if valid_mid:
                early = self._early_subacks.pop(mid, None)
                self._early_subacks.clear()
                if early is not None:
                    accepted, reason_codes = early
                    self._pending_scan_sub_mid = None
                    if accepted:
                        self._scan_sub_state = _SCAN_SUB_ACKNOWLEDGED
                    else:
                        self._scan_sub_state = _SCAN_SUB_FAILED
                        warn_msg = (
                            f"MQTT subscription rejected for {sub_topic} "
                            f"(mid={mid}, reason_codes={reason_codes!r})"
                        )
                    self._sub_cond.notify_all()
                else:
                    self._pending_scan_sub_mid = mid
                    self._scan_sub_state = _SCAN_SUB_PENDING
            else:
                self._early_subacks.clear()
                self._pending_scan_sub_mid = None
                self._scan_sub_state = _SCAN_SUB_PENDING
        if warn_msg is not None:
            self._warn_throttled(warn_msg)
        return True

    def subscribe_scan_requests(
        self,
        handler: Callable[[bytes], None],
        topic: str = TRUSTED_SCAN_REQUEST_TOPIC,
    ) -> bool:
        """Register and subscribe to the exact private scan-request topic (trusted mode only)."""
        if not self._is_trusted:
            raise ValueError("Scan request subscription is only allowed in trusted MQTT mode")
        if topic != TRUSTED_SCAN_REQUEST_TOPIC:
            raise ValueError(
                f"Scan request topic must be exact {TRUSTED_SCAN_REQUEST_TOPIC!r}, got: {topic!r}"
            )
        if not callable(handler):
            raise ValueError("scan_request_handler must be callable")
        with self._sub_cond:
            if self._closed:
                return False
            self.scan_request_topic = topic
            self._scan_request_handler = handler
            self._client.on_message = self._on_message
            self._client.on_subscribe = self._on_subscribe
            self._reset_scan_subscription_locked()
            should_subscribe = self._started and self._connected.is_set()
        if should_subscribe:
            return self._subscribe_scan_topic(self._client, topic)
        return True

    def wait_for_scan_subscription(self, timeout: float = DEFAULT_SUBSCRIBE_TIMEOUT) -> bool:
        """Wait up to timeout seconds for broker SUBACK confirming the scan-request subscription."""
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError(
                f"Subscription wait timeout must be a finite non-negative number, got: {timeout!r}"
            )
        timeout_val = float(timeout)
        if not math.isfinite(timeout_val) or timeout_val < 0.0:
            raise ValueError(
                f"Subscription wait timeout must be a finite non-negative number, got: {timeout!r}"
            )

        deadline = time.monotonic() + timeout_val
        with self._sub_cond:
            while True:
                if self._closed or not self._is_trusted or self.scan_request_topic is None:
                    return False
                if self._scan_sub_state == _SCAN_SUB_ACKNOWLEDGED:
                    return True
                if self._scan_sub_state == _SCAN_SUB_FAILED:
                    return False
                if self._scan_sub_state == _SCAN_SUB_IDLE and not self._started:
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
                self._sub_cond.wait(timeout=remaining)

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        is_failure = getattr(reason_code, "is_failure", reason_code != 0)
        if not is_failure:
            sub_topic: Optional[str] = None
            with self._sub_cond:
                if self._is_trusted and self.scan_request_topic is not None:
                    sub_topic = self.scan_request_topic
            if sub_topic is not None:
                self._subscribe_scan_topic(client, sub_topic)
            late_topic: Optional[str] = None
            with self._sub_cond:
                self._connected.set()
                if (
                    sub_topic is None
                    and self._is_trusted
                    and self.scan_request_topic is not None
                    and self._scan_sub_state == _SCAN_SUB_IDLE
                ):
                    late_topic = self.scan_request_topic
            if late_topic is not None:
                self._subscribe_scan_topic(client, late_topic)
        else:
            with self._sub_cond:
                self._connected.clear()
                self._reset_scan_subscription_locked()
            self._warn_throttled(f"MQTT connection refused ({reason_code})")

    def _on_subscribe(
        self,
        client: Any,
        userdata: Any,
        mid: int,
        reason_code_list: Any,
        properties: Any,
    ) -> None:
        if self._closed or not self._is_trusted:
            return
        accepted = _is_suback_accepted(reason_code_list)
        warn_msg: Optional[str] = None
        with self._sub_cond:
            if self._closed:
                return
            if self._pending_scan_sub_mid is not None and mid == self._pending_scan_sub_mid:
                self._pending_scan_sub_mid = None
                if accepted:
                    self._scan_sub_state = _SCAN_SUB_ACKNOWLEDGED
                else:
                    self._scan_sub_state = _SCAN_SUB_FAILED
                    warn_msg = (
                        f"MQTT subscription rejected for {self.scan_request_topic} "
                        f"(mid={mid}, reason_codes={reason_code_list!r})"
                    )
                self._sub_cond.notify_all()
            elif self._scan_sub_in_flight and isinstance(mid, int) and not isinstance(mid, bool):
                if len(self._early_subacks) >= _MAX_EARLY_SUBACKS:
                    self._early_subacks.pop(next(iter(self._early_subacks)))
                self._early_subacks[mid] = (accepted, reason_code_list)
        if warn_msg is not None:
            self._warn_throttled(warn_msg)

    def _on_message(self, client, userdata, message) -> None:
        if self._closed or not self._is_trusted:
            return
        if getattr(message, "topic", None) != TRUSTED_SCAN_REQUEST_TOPIC:
            return
        if bool(getattr(message, "retain", False)):
            return
        payload = getattr(message, "payload", b"")
        if isinstance(payload, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(payload)
        elif isinstance(payload, str):
            try:
                raw_bytes = payload.encode("utf-8", errors="strict")
            except UnicodeEncodeError:
                return
        else:
            return
        if not raw_bytes or len(raw_bytes) > MAX_SCAN_COMMAND_BYTES:
            return
        with self._sub_lock:
            if (
                self._closed
                or not self._connected.is_set()
                or self._scan_sub_state != _SCAN_SUB_ACKNOWLEDGED
            ):
                return
            handler = self._scan_request_handler
        if handler is None:
            return
        try:
            handler(raw_bytes)
        except Exception as exc:
            self._warn_throttled(f"Scan request handler error: {exc}")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        with self._sub_cond:
            self._connected.clear()
            self._reset_scan_subscription_locked()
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

    def _publish_payload(
        self,
        payload_str: str,
        wait_timeout: float = 0.0,
        *,
        topic: Optional[str] = None,
    ) -> bool:
        if not self._started or self._closed:
            return False
        target_topic = self.topic if topic is None else topic
        try:
            info = self._client.publish(target_topic, payload=payload_str, qos=0, retain=False)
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

    def publish_scan_status(
        self,
        status: str,
        scan_id: str,
        camera_id: str,
        *,
        person_id: Optional[str] = None,
        wait_timeout: float = 0.0,
    ) -> bool:
        """Publish a non-retained face_scan_status payload to the private scan status topic."""
        if not self._is_trusted:
            raise ValueError("face_scan_status publishing is only allowed in trusted MQTT mode")
        payload = serialize_json(
            make_scan_status_event(
                status=status,
                scan_id=scan_id,
                camera_id=camera_id,
                person_id=person_id,
            )
        )
        return self._publish_payload(
            payload,
            wait_timeout=wait_timeout,
            topic=TRUSTED_SCAN_STATUS_TOPIC,
        )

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
        with self._sub_cond:
            self._closed = True
            self._connected.clear()
            self._reset_scan_subscription_locked()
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
