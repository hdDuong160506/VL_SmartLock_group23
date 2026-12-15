"""On-demand OV3660 scan command parsing, session lifecycle, and bounded scan execution."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
import threading
import time
from typing import Any, Callable, Mapping, Optional
import uuid

import camera_source
import mqtt_output
import recognition

MAX_COMMAND_BYTES = mqtt_output.MAX_SCAN_COMMAND_BYTES
MAX_FUTURE_EXPIRES_MS = 12_000

COMMAND_TYPE_REQUEST = "face_scan_request"
COMMAND_TYPE_CANCEL = "face_scan_cancel"
VALID_COMMAND_TYPES = (COMMAND_TYPE_REQUEST, COMMAND_TYPE_CANCEL)

DEFAULT_REQUIRED_CONSECUTIVE = 3
DEFAULT_MAX_REPLAY_IDS = 512
DEFAULT_MAX_CONSECUTIVE_CAMERA_ERRORS = 5
DEFAULT_IDLE_POLL_SECONDS = 0.25


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {token!r}")


def _strict_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def _default_now_ms() -> int:
    return int(time.time() * 1000)


def parse_scan_command(
    payload: Any,
    *,
    retained: bool,
    camera_id: str,
    now_ms: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Validate and sanitize a private MQTT scan request/cancel payload.

    Returns a sanitized dict with keys (type, scan_id, camera_id, expires_at)
    or None on any invalid, retained, stale, >12s future, or mismatched input.
    Never raises on untrusted broker data.
    """
    try:
        if retained:
            return None

        expected_camera_id = recognition.validate_camera_id(camera_id)

        if now_ms is None:
            current_ms = _default_now_ms()
        elif isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            return None
        else:
            current_ms = now_ms

        if isinstance(payload, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(payload)
        elif isinstance(payload, str):
            raw_bytes = payload.encode("utf-8", errors="strict")
        else:
            return None

        if not raw_bytes or len(raw_bytes) > MAX_COMMAND_BYTES:
            return None

        text = raw_bytes.decode("utf-8", errors="strict")
        data = json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_strict_object_pairs,
        )
        if not isinstance(data, dict):
            return None

        cmd_type = data.get("type")
        if not isinstance(cmd_type, str) or cmd_type not in VALID_COMMAND_TYPES:
            return None

        valid_scan_id = recognition.validate_scan_id(data.get("scan_id"))
        valid_camera_id = recognition.validate_camera_id(data.get("camera_id"))
        if valid_camera_id != expected_camera_id:
            return None

        expires_at = data.get("expires_at")
        if isinstance(expires_at, bool) or not isinstance(expires_at, int):
            return None
        if expires_at <= current_ms:
            return None
        if (expires_at - current_ms) > MAX_FUTURE_EXPIRES_MS:
            return None

        return {
            "type": cmd_type,
            "scan_id": valid_scan_id,
            "camera_id": valid_camera_id,
            "expires_at": expires_at,
        }
    except Exception:
        return None


@dataclass
class ScanSession:
    """Single active or pending on-demand scan session."""

    scan_id: str
    camera_id: str
    expires_at_ms: int
    deadline_monotonic: float
    session_id: str
    cancelled: bool = False
    started: bool = False


class ScanSessionController:
    """Thread-safe coordinator for single-slot on-demand scans with bounded replay protection."""

    def __init__(
        self,
        camera_id: str,
        *,
        max_replay_ids: int = DEFAULT_MAX_REPLAY_IDS,
        now_ms_fn: Callable[[], int] = _default_now_ms,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if isinstance(max_replay_ids, bool) or not isinstance(max_replay_ids, int) or max_replay_ids < 1:
            raise ValueError("max_replay_ids must be a positive integer")
        self.camera_id = recognition.validate_camera_id(camera_id)
        self._max_replay_ids = max_replay_ids
        self._now_ms_fn = now_ms_fn
        self._monotonic_fn = monotonic_fn

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._active_scan: Optional[ScanSession] = None
        self._seen_scan_ids: OrderedDict[str, int] = OrderedDict()
        self._closed = False
        self._model_failed = False

    def monotonic(self) -> float:
        return float(self._monotonic_fn())

    @property
    def is_model_failed(self) -> bool:
        with self._lock:
            return self._model_failed

    def is_closed(self) -> bool:
        with self._lock:
            return self._closed or self._model_failed

    def is_cancelled(self, scan: ScanSession) -> bool:
        with self._lock:
            return bool(scan.cancelled)

    def handle_command_bytes(self, payload: Any, *, retained: bool = False) -> bool:
        """Validate and enqueue/cancel from the MQTT network callback without touching camera."""
        now_ms = int(self._now_ms_fn())
        cmd = parse_scan_command(
            payload,
            retained=retained,
            camera_id=self.camera_id,
            now_ms=now_ms,
        )
        if cmd is None:
            return False

        with self._lock:
            if self._closed or self._model_failed:
                return False

            cmd_type = cmd["type"]
            scan_id = cmd["scan_id"]

            if cmd_type == COMMAND_TYPE_REQUEST:
                if scan_id in self._seen_scan_ids:
                    return False
                if self._active_scan is not None:
                    return False

                remaining_s = (cmd["expires_at"] - now_ms) / 1000.0
                deadline = self._monotonic_fn() + remaining_s
                self._seen_scan_ids[scan_id] = cmd["expires_at"]
                while len(self._seen_scan_ids) > self._max_replay_ids:
                    self._seen_scan_ids.popitem(last=False)

                self._active_scan = ScanSession(
                    scan_id=scan_id,
                    camera_id=cmd["camera_id"],
                    expires_at_ms=cmd["expires_at"],
                    deadline_monotonic=deadline,
                    session_id=uuid.uuid4().hex,
                )
                self._cond.notify_all()
                return True

            if cmd_type == COMMAND_TYPE_CANCEL:
                if self._active_scan is None or self._active_scan.scan_id != scan_id:
                    return False
                self._active_scan.cancelled = True
                self._cond.notify_all()
                return True

            return False

    def wait_for_scan(self, timeout: float = DEFAULT_IDLE_POLL_SECONDS) -> Optional[ScanSession]:
        """Wait up to timeout seconds for a pending scan session without touching the camera."""
        wait_s = max(0.0, float(timeout))
        with self._cond:
            if self._closed or self._model_failed:
                return None
            if self._active_scan is not None:
                return self._active_scan
            if wait_s > 0.0:
                self._cond.wait(timeout=wait_s)
            if self._closed or self._model_failed:
                return None
            return self._active_scan

    def wait_interruptible(self, scan: ScanSession, timeout: float) -> bool:
        """Sleep up to timeout seconds, returning True immediately on cancel or close."""
        wait_s = max(0.0, float(timeout))
        with self._cond:
            if scan.cancelled or self._closed or self._model_failed:
                return True
            if wait_s > 0.0:
                self._cond.wait(timeout=wait_s)
            return bool(scan.cancelled or self._closed or self._model_failed)

    def complete_scan(self, scan: ScanSession) -> None:
        """Release the active scan slot after a terminal status has been handled."""
        with self._lock:
            if self._active_scan is scan:
                self._active_scan = None

    def fail_closed(self) -> None:
        """Permanently reject new scans after a model error."""
        with self._cond:
            self._model_failed = True
            self._closed = True
            self._cond.notify_all()

    def close(self) -> None:
        """Stop accepting scans and wake any waiting scan loop."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()


def execute_scan(
    scan: ScanSession,
    controller: ScanSessionController,
    *,
    camera_factory: Callable[[], camera_source.FrameSource],
    detector: Any,
    recognizer: Any,
    labels: Mapping[int, Mapping[str, Any]],
    threshold: float,
    capture_interval: float,
    emit_event: Callable[[dict[str, Any]], dict[str, Any]],
    emit_error: Callable[[str, int], None],
    publish_scan_status: Callable[..., bool],
    check_model_valid: Callable[[], bool],
    maybe_heartbeat: Optional[Callable[[], Any]] = None,
    required_consecutive: int = DEFAULT_REQUIRED_CONSECUTIVE,
    max_consecutive_camera_errors: int = DEFAULT_MAX_CONSECUTIVE_CAMERA_ERRORS,
) -> str:
    """Execute one on-demand scan sequentially on the scan thread and emit terminal status."""
    started = False
    frame_seq = 0

    def _emit_status(
        status: str,
        *,
        person_id: Optional[str] = None,
        wait_timeout: float = 0.0,
    ) -> str:
        publish_scan_status(
            status,
            scan.scan_id,
            scan.camera_id,
            person_id=person_id,
            wait_timeout=wait_timeout,
        )
        return status

    try:
        if controller.is_cancelled(scan):
            return _emit_status(mqtt_output.SCAN_STATUS_CANCELLED)
        if controller.is_closed():
            return _emit_status(mqtt_output.SCAN_STATUS_CANCELLED, wait_timeout=0.5)
        if controller.monotonic() >= scan.deadline_monotonic:
            return _emit_status(mqtt_output.SCAN_STATUS_TIMEOUT)
        if not check_model_valid():
            controller.fail_closed()
            frame_seq += 1
            emit_error(
                "Trained model was invalidated or modified on disk; "
                "stopping recognition until retrained/reloaded.",
                frame_seq,
            )
            return _emit_status(mqtt_output.SCAN_STATUS_MODEL_ERROR, wait_timeout=1.0)

        started = True
        scan.started = True
        _emit_status(mqtt_output.SCAN_STATUS_STARTED)

        consecutive_person: Optional[str] = None
        consecutive_count = 0
        consecutive_camera_errors = 0
        last_attempt_camera_error = False

        try:
            with camera_factory() as cam:
                raw_base_timeout = getattr(cam, "timeout", None)
                base_timeout: Optional[float] = (
                    float(raw_base_timeout)
                    if (
                        not isinstance(raw_base_timeout, bool)
                        and isinstance(raw_base_timeout, (int, float))
                        and float(raw_base_timeout) > 0.0
                    )
                    else None
                )

                while True:
                    if controller.is_cancelled(scan) or controller.is_closed():
                        return _emit_status(
                            mqtt_output.SCAN_STATUS_CANCELLED,
                            wait_timeout=0.5 if controller.is_closed() else 0.0,
                        )

                    remaining = scan.deadline_monotonic - controller.monotonic()
                    if remaining <= 0.0:
                        break

                    if not check_model_valid():
                        controller.fail_closed()
                        frame_seq += 1
                        emit_error(
                            "Trained model was invalidated or modified on disk; "
                            "stopping recognition until retrained/reloaded.",
                            frame_seq,
                        )
                        return _emit_status(mqtt_output.SCAN_STATUS_MODEL_ERROR, wait_timeout=1.0)

                    if maybe_heartbeat is not None:
                        maybe_heartbeat()

                    if base_timeout is not None:
                        try:
                            cam.timeout = min(base_timeout, max(0.1, remaining))  # type: ignore[attr-defined]
                        except Exception:
                            pass

                    attempt_started = controller.monotonic()
                    frame_seq += 1
                    frame = None
                    read_error: Optional[str] = None

                    try:
                        frame = cam.read()
                    except (camera_source.CameraSourceError, OSError) as exc:
                        read_error = str(exc)
                    else:
                        if frame is None:
                            read_error = "ESP32 camera returned no frame"

                    if controller.is_cancelled(scan) or controller.is_closed():
                        return _emit_status(
                            mqtt_output.SCAN_STATUS_CANCELLED,
                            wait_timeout=0.5 if controller.is_closed() else 0.0,
                        )

                    if controller.monotonic() >= scan.deadline_monotonic:
                        if read_error is not None:
                            last_attempt_camera_error = True
                        break

                    if read_error is not None:
                        consecutive_person = None
                        consecutive_count = 0
                        consecutive_camera_errors += 1
                        last_attempt_camera_error = True
                        emit_error(read_error, frame_seq)

                        if consecutive_camera_errors >= max_consecutive_camera_errors:
                            return _emit_status(mqtt_output.SCAN_STATUS_CAMERA_ERROR)

                        remaining_after = scan.deadline_monotonic - controller.monotonic()
                        if remaining_after <= 0.0:
                            break
                        retry_wait = min(capture_interval, 0.5, remaining_after)
                        if retry_wait > 0.0:
                            controller.wait_interruptible(scan, retry_wait)
                        continue

                    last_attempt_camera_error = False
                    consecutive_camera_errors = 0

                    try:
                        event = recognition.evaluate(
                            frame=frame,
                            detector=detector,
                            recognizer=recognizer,
                            labels=labels,
                            threshold=threshold,
                            source=recognition.SOURCE_ESP32_CAMERA,
                            camera_id=scan.camera_id,
                            session_id=scan.session_id,
                            frame_seq=frame_seq,
                            scan_id=scan.scan_id,
                        )
                    except Exception as exc:
                        controller.fail_closed()
                        emit_error(f"Face recognition model evaluation failed: {exc}", frame_seq)
                        return _emit_status(mqtt_output.SCAN_STATUS_MODEL_ERROR, wait_timeout=1.0)

                    if controller.is_cancelled(scan) or controller.is_closed():
                        return _emit_status(
                            mqtt_output.SCAN_STATUS_CANCELLED,
                            wait_timeout=0.5 if controller.is_closed() else 0.0,
                        )

                    if controller.monotonic() >= scan.deadline_monotonic:
                        break

                    if not check_model_valid():
                        controller.fail_closed()
                        emit_error(
                            "Trained model was invalidated or modified on disk; "
                            "stopping recognition until retrained/reloaded.",
                            frame_seq,
                        )
                        return _emit_status(mqtt_output.SCAN_STATUS_MODEL_ERROR, wait_timeout=1.0)

                    pub_event = emit_event(event)
                    result = pub_event.get("result")
                    matched_person = pub_event.get("person_id")
                    if (
                        result == recognition.STATUS_RECOGNIZED
                        and isinstance(matched_person, str)
                        and matched_person
                    ):
                        if matched_person == consecutive_person:
                            consecutive_count += 1
                        else:
                            consecutive_person = matched_person
                            consecutive_count = 1
                    else:
                        consecutive_person = None
                        consecutive_count = 0

                    if consecutive_count >= required_consecutive:
                        if controller.is_cancelled(scan) or controller.is_closed():
                            return _emit_status(
                                mqtt_output.SCAN_STATUS_CANCELLED,
                                wait_timeout=0.5 if controller.is_closed() else 0.0,
                            )
                        if controller.monotonic() >= scan.deadline_monotonic:
                            break
                        if not check_model_valid():
                            controller.fail_closed()
                            return _emit_status(
                                mqtt_output.SCAN_STATUS_MODEL_ERROR,
                                wait_timeout=1.0,
                            )
                        return _emit_status(
                            mqtt_output.SCAN_STATUS_RECOGNIZED,
                            person_id=consecutive_person,
                        )

                    elapsed = max(0.0, controller.monotonic() - attempt_started)
                    sleep_s = capture_interval - elapsed
                    remaining_after = scan.deadline_monotonic - controller.monotonic()
                    if remaining_after <= 0.0:
                        break
                    if sleep_s > 0.0:
                        controller.wait_interruptible(scan, min(sleep_s, remaining_after))
        except (camera_source.CameraSourceError, OSError) as exc:
            frame_seq += 1
            emit_error(str(exc), frame_seq)
            return _emit_status(mqtt_output.SCAN_STATUS_CAMERA_ERROR)

        if controller.is_cancelled(scan) or controller.is_closed():
            return _emit_status(
                mqtt_output.SCAN_STATUS_CANCELLED,
                wait_timeout=0.5 if controller.is_closed() else 0.0,
            )
        if last_attempt_camera_error:
            return _emit_status(mqtt_output.SCAN_STATUS_CAMERA_ERROR)
        return _emit_status(mqtt_output.SCAN_STATUS_TIMEOUT)
    except KeyboardInterrupt:
        controller.close()
        if started:
            try:
                _emit_status(mqtt_output.SCAN_STATUS_CANCELLED, wait_timeout=0.5)
            except Exception:
                pass
        raise
    finally:
        controller.complete_scan(scan)
