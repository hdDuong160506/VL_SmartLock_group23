"""CLI entrypoint for the local W12 SmartLock face recognition pipeline."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable, Optional, Sequence, Tuple
import uuid

import cv2

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import camera_source
import enrollment
import mqtt_output
import recognition
import scan_session
import training

DEFAULT_DATA_ROOT = SCRIPT_DIR.parent
DEFAULT_ENROLL_SAMPLES = 5
DEFAULT_ENROLL_INTERVAL = 0.4
DEFAULT_ENROLL_MAX_WAIT = 30.0
DEFAULT_DEDUP_SECONDS = 3.0
DEFAULT_CAMERA_ID = recognition.DEFAULT_CAMERA_ID
DEFAULT_CAPTURE_INTERVAL = 0.8
DEFAULT_SCAN_SUBSCRIBE_TIMEOUT = mqtt_output.DEFAULT_SUBSCRIBE_TIMEOUT
ENROLL_PREVIEW_WINDOW = "W12 Webcam Enrollment"
ENROLL_PREVIEW_WAIT_MS = 30
RECOGNIZE_PREVIEW_WINDOW = "W12 Webcam Recognition"
RECOGNIZE_PREVIEW_WAIT_MS = 30
_DEFAULT_CV2_ERROR = cv2.error


class _EnrollmentCancelled(RuntimeError):
    """Raised when the user cancels interactive webcam enrollment."""


def _cv2_error_type() -> Any:
    return getattr(cv2, "error", _DEFAULT_CV2_ERROR)


def _eprint(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _emit_event(
    event: dict[str, Any],
    publisher: Optional[mqtt_output.MqttPublisher] = None,
    publish_wait: float = 0.0,
) -> dict[str, Any]:
    pub = mqtt_output.public_event(event)
    print(mqtt_output.serialize_json(pub), file=sys.stdout, flush=True)
    if event.get("display_name"):
        _eprint(
            f"[diag] result={pub['result']} person_id={pub['person_id']} "
            f"name={event['display_name']} distance={pub['distance']}"
        )
    if publisher is not None:
        publisher.publish_event(pub, wait_timeout=publish_wait)
    return pub


def _validate_capture_interval(interval: Any) -> float:
    if isinstance(interval, bool) or not isinstance(interval, (int, float)):
        raise ValueError(
            f"--capture-interval must be a finite positive number, got: {interval!r}"
        )
    value = float(interval)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(
            f"--capture-interval must be a finite positive number, got: {interval!r}"
        )
    return value


def _emit_error(
    message: str,
    threshold: float,
    source: str,
    publisher: Optional[mqtt_output.MqttPublisher] = None,
    publish_wait: float = 0.0,
    *,
    camera_id: Optional[str] = None,
    session_id: Optional[str] = None,
    frame_seq: Optional[int] = None,
    scan_id: Optional[str] = None,
) -> int:
    _eprint(f"Error: {message}")
    err = recognition.make_error_event(
        threshold=threshold,
        source=source,
        face_count=0,
        camera_id=camera_id,
        session_id=session_id,
        frame_seq=frame_seq,
        scan_id=scan_id,
    )
    _emit_event(err, publisher=publisher, publish_wait=publish_wait)
    return 1


def _draw_enroll_preview(
    frame: Any,
    face_count: int,
    captured: int,
    samples: int,
    capturing: bool,
) -> Any:
    display = frame.copy()
    shape = getattr(display, "shape", None)
    if not shape or len(shape) < 2:
        return display

    height, width = int(shape[0]), int(shape[1])
    if height <= 0 or width <= 0:
        return display

    if face_count == 1:
        color = (0, 220, 0)
        status = "1 face ready - hold steady" if capturing else "1 face centered - ready"
    elif face_count == 0:
        color = (0, 200, 255)
        status = "No face - center one face"
    else:
        color = (0, 0, 255)
        status = f"Multiple faces ({face_count}) - show one face"

    guide_w = max(1, int(width * 0.45))
    guide_h = max(1, int(height * 0.65))
    x1 = (width - guide_w) // 2
    y1 = (height - guide_h) // 2
    x2 = x1 + guide_w
    y2 = y1 + guide_h

    if hasattr(cv2, "rectangle"):
        cv2.rectangle(display, (x1, y1), (x2, y2), color, 2)

    if hasattr(cv2, "putText"):
        font = getattr(cv2, "FONT_HERSHEY_SIMPLEX", 0)
        line_type = getattr(cv2, "LINE_AA", 16)
        hint = "Capturing... | Esc/Q: cancel" if capturing else "Space/Enter: start | Esc/Q: cancel"
        count_text = f"Captured: {captured}/{samples}"
        cv2.putText(display, status, (16, 28), font, 0.65, color, 2, line_type)
        cv2.putText(display, count_text, (16, 56), font, 0.65, (255, 255, 255), 2, line_type)
        cv2.putText(display, hint, (16, max(84, height - 16)), font, 0.55, (255, 255, 255), 2, line_type)

    return display


def _draw_recognize_preview(frame: Any, pub: dict[str, Any]) -> Any:
    display = frame.copy() if hasattr(frame, "copy") else frame
    shape = getattr(display, "shape", None)
    if not shape or len(shape) < 2:
        return display

    height, width = int(shape[0]), int(shape[1])
    if height <= 0 or width <= 0:
        return display

    result = str(pub.get("result", recognition.STATUS_ERROR))
    person_id = pub.get("person_id")
    face_count = pub.get("face_count", 0)
    distance = pub.get("distance")
    threshold = pub.get("threshold")

    if result == recognition.STATUS_RECOGNIZED:
        color = (0, 220, 0)
        status_text = f"{result}: {person_id}" if person_id else result
    elif result == recognition.STATUS_UNKNOWN:
        color = (0, 165, 255)
        status_text = result
    elif result == recognition.STATUS_NO_FACE:
        color = (0, 220, 255)
        status_text = result
    elif result == recognition.STATUS_MULTIPLE_FACES:
        color = (0, 0, 255)
        status_text = f"{result} ({face_count})"
    else:
        color = (0, 0, 255)
        status_text = result

    is_gray = len(shape) == 2 or (len(shape) >= 3 and int(shape[2]) == 1)
    status_color = (255, 255, 255) if is_gray else color

    if distance is not None and threshold is not None:
        metrics_text = f"dist={float(distance):.1f} / thr={float(threshold):.1f} (smaller=closer)"
    elif threshold is not None:
        metrics_text = f"thr={float(threshold):.1f}"
    elif distance is not None:
        metrics_text = f"dist={float(distance):.1f}"
    else:
        metrics_text = ""

    hint_text = "Esc/Q or close window to stop"
    top_band_h = min(height, 68)
    hint_band_h = min(height, 28)
    hint_y1 = max(0, height - hint_band_h)

    if hasattr(cv2, "rectangle"):
        filled = getattr(cv2, "FILLED", -1)
        cv2.rectangle(display, (0, 0), (width - 1, top_band_h - 1), (0, 0, 0), filled)
        if hint_y1 >= top_band_h:
            cv2.rectangle(display, (0, hint_y1), (width - 1, height - 1), (0, 0, 0), filled)

    if hasattr(cv2, "putText"):
        font = getattr(cv2, "FONT_HERSHEY_SIMPLEX", 0)
        line_type = getattr(cv2, "LINE_AA", 16)
        cv2.putText(display, status_text, (12, 26), font, 0.65, status_color, 2, line_type)
        if metrics_text:
            cv2.putText(display, metrics_text, (12, 54), font, 0.55, (255, 255, 255), 1, line_type)
        cv2.putText(display, hint_text, (12, max(64, height - 8)), font, 0.5, (220, 220, 220), 1, line_type)

    return display


def _is_preview_window_closed(window_name: str) -> bool:
    prop_visible = getattr(cv2, "WND_PROP_VISIBLE", 1)
    try:
        return float(cv2.getWindowProperty(window_name, prop_visible)) < 1.0
    except _cv2_error_type():
        return True


def _decode_preview_key(raw_key: Any) -> int:
    return (raw_key & 0xFF) if isinstance(raw_key, int) and raw_key >= 0 else -1


def _check_preview_stop(window_name: str, raw_key: Any) -> Optional[str]:
    if _is_preview_window_closed(window_name):
        return "closed"
    if _decode_preview_key(raw_key) in (27, ord("q"), ord("Q")):
        return "key"
    return None


def _collect_stream_enrollment_frames(
    source_factory: Callable[[], camera_source.FrameSource],
    samples: int,
    detector: recognition.HaarDetector,
    sample_interval: float = DEFAULT_ENROLL_INTERVAL,
    max_wait: float = DEFAULT_ENROLL_MAX_WAIT,
    preview: bool = True,
    *,
    source_label: str = "Webcam",
    retry_camera_errors: bool = False,
) -> list[Any]:
    if isinstance(samples, bool) or not isinstance(samples, int) or samples <= 0:
        raise ValueError("--samples must be a positive integer")
    if (
        isinstance(max_wait, bool)
        or not isinstance(max_wait, (int, float))
        or not math.isfinite(float(max_wait))
        or float(max_wait) <= 0.0
    ):
        raise ValueError("--max-wait must be a positive number")
    if (
        isinstance(sample_interval, bool)
        or not isinstance(sample_interval, (int, float))
        or not math.isfinite(float(sample_interval))
        or float(sample_interval) < 0.0
    ):
        raise ValueError("--sample-interval must be a finite non-negative number")

    max_wait_val = float(max_wait)
    sample_interval_val = float(sample_interval)
    collected: list[Any] = []
    last_accept = 0.0

    if not preview:
        start_time = time.monotonic()
        with source_factory() as source:
            while len(collected) < samples:
                now = time.monotonic()
                remaining = max_wait_val - (now - start_time)
                if remaining <= 0.0:
                    raise TimeoutError(
                        f"Timed out after {max_wait_val:.1f}s collecting {samples} single-face sample(s) "
                        f"(captured {len(collected)})"
                    )
                try:
                    frame = source.read()
                except (camera_source.CameraSourceError, OSError) as exc:
                    if not retry_camera_errors:
                        raise
                    _eprint(f"[enroll] {source_label} read failed ({exc}); retrying...")
                    wait_left = max_wait_val - (time.monotonic() - start_time)
                    if wait_left <= 0.0:
                        raise TimeoutError(
                            f"Timed out after {max_wait_val:.1f}s collecting {samples} single-face sample(s) "
                            f"(captured {len(collected)})"
                        ) from exc
                    time.sleep(min(0.1, wait_left))
                    continue

                if frame is None:
                    if not retry_camera_errors:
                        raise camera_source.CameraSourceError(f"{source_label} returned no frame")
                    wait_left = max_wait_val - (time.monotonic() - start_time)
                    if wait_left > 0.0:
                        time.sleep(min(0.1, wait_left))
                    continue

                crops = detector.detect(frame)
                sample_now = time.monotonic() if retry_camera_errors else now
                if len(crops) == 1 and (not collected or (sample_now - last_accept) >= sample_interval_val):
                    collected.append(frame)
                    last_accept = sample_now
                    _eprint(f"[enroll] Captured sample {len(collected)}/{samples}")
                else:
                    if retry_camera_errors:
                        wait_left = max_wait_val - (sample_now - start_time)
                        if wait_left > 0.0:
                            time.sleep(min(0.05, wait_left))
                    else:
                        time.sleep(0.05)

        return collected

    capturing = False
    preview_start = time.monotonic()
    capture_start: Optional[float] = None
    window_opened = False

    with source_factory() as source:
        try:
            while len(collected) < samples:
                now = time.monotonic()
                if not capturing:
                    remaining = max_wait_val - (now - preview_start)
                    if remaining <= 0.0:
                        raise TimeoutError(
                            f"Timed out after {max_wait_val:.1f}s waiting in {source_label.lower()} preview for "
                            f"Space/Enter confirmation (--max-wait={max_wait_val:.1f}s applies separately "
                            "to preview readiness and post-confirmation sampling)"
                        )
                else:
                    assert capture_start is not None
                    remaining = max_wait_val - (now - capture_start)
                    if remaining <= 0.0:
                        raise TimeoutError(
                            f"Timed out after {max_wait_val:.1f}s collecting {samples} single-face sample(s) "
                            f"(captured {len(collected)})"
                        )

                attempt_started = time.monotonic()
                read_error: Optional[str] = None
                try:
                    frame = source.read()
                except (camera_source.CameraSourceError, OSError) as exc:
                    if not retry_camera_errors:
                        raise
                    read_error = f"[enroll] {source_label} read failed ({exc}); retrying..."
                    frame = None
                else:
                    if frame is None:
                        if not retry_camera_errors:
                            raise camera_source.CameraSourceError(f"{source_label} returned no frame")
                        read_error = ""

                if read_error is not None:
                    if read_error:
                        _eprint(read_error)
                    if window_opened:
                        try:
                            raw_key = cv2.waitKey(ENROLL_PREVIEW_WAIT_MS)
                        except _cv2_error_type() as ui_exc:
                            raise RuntimeError(
                                f"{source_label} enrollment preview UI failed ({ui_exc}). "
                                "Re-run with --no-preview for headless/scripted capture."
                            ) from ui_exc
                        stop_reason = _check_preview_stop(ENROLL_PREVIEW_WINDOW, raw_key)
                        if stop_reason == "closed":
                            raise _EnrollmentCancelled(
                                f"{source_label} enrollment cancelled (preview window closed)."
                            )
                        if stop_reason == "key":
                            raise _EnrollmentCancelled(f"{source_label} enrollment cancelled by user.")
                    elapsed = max(0.0, time.monotonic() - attempt_started)
                    wait_left = remaining - elapsed
                    pace_left = 0.1 - elapsed
                    if wait_left > 0.0 and pace_left > 0.0:
                        time.sleep(min(pace_left, wait_left))
                    continue

                crops = detector.detect(frame)
                face_count = len(crops)

                try:
                    display = _draw_enroll_preview(
                        frame,
                        face_count=face_count,
                        captured=len(collected),
                        samples=samples,
                        capturing=capturing,
                    )
                    cv2.imshow(ENROLL_PREVIEW_WINDOW, display)
                    if not window_opened:
                        window_opened = True
                        _eprint(
                            f"[enroll] Preview window '{ENROLL_PREVIEW_WINDOW}' open. "
                            "Center one face and press Space/Enter to start, or Esc/Q/close to cancel."
                        )
                    raw_key = cv2.waitKey(ENROLL_PREVIEW_WAIT_MS)
                except _cv2_error_type() as exc:
                    raise RuntimeError(
                        f"{source_label} enrollment preview UI failed ({exc}). "
                        "Re-run with --no-preview for headless/scripted capture."
                    ) from exc

                stop_reason = _check_preview_stop(ENROLL_PREVIEW_WINDOW, raw_key)
                if stop_reason == "closed":
                    raise _EnrollmentCancelled(f"{source_label} enrollment cancelled (preview window closed).")
                if stop_reason == "key":
                    raise _EnrollmentCancelled(f"{source_label} enrollment cancelled by user.")

                key = _decode_preview_key(raw_key)
                if not capturing and key in (32, 13, 10):
                    capturing = True
                    capture_start = time.monotonic()
                    sample_now = capture_start
                    _eprint("[enroll] Capture started. Hold one face centered.")
                elif capturing:
                    sample_now = time.monotonic()
                else:
                    continue

                if face_count == 1 and (not collected or (sample_now - last_accept) >= sample_interval_val):
                    collected.append(frame)
                    last_accept = sample_now
                    _eprint(f"[enroll] Captured sample {len(collected)}/{samples}")
        finally:
            if window_opened:
                try:
                    cv2.destroyWindow(ENROLL_PREVIEW_WINDOW)
                except _cv2_error_type():
                    pass

    return collected


def _collect_webcam_enrollment_frames(
    webcam_index: int,
    samples: int,
    detector: recognition.HaarDetector,
    sample_interval: float = DEFAULT_ENROLL_INTERVAL,
    max_wait: float = DEFAULT_ENROLL_MAX_WAIT,
    preview: bool = True,
) -> list[Any]:
    return _collect_stream_enrollment_frames(
        source_factory=lambda: camera_source.WebcamSource(webcam_index),
        samples=samples,
        detector=detector,
        sample_interval=sample_interval,
        max_wait=max_wait,
        preview=preview,
        source_label="Webcam",
        retry_camera_errors=False,
    )


def _collect_esp32_enrollment_frames(
    esp32_url: str,
    samples: int,
    detector: recognition.HaarDetector,
    sample_interval: float = DEFAULT_ENROLL_INTERVAL,
    max_wait: float = DEFAULT_ENROLL_MAX_WAIT,
    preview: bool = True,
) -> list[Any]:
    camera_source.validate_esp32_capture_url(esp32_url)
    bounded_timeout = (
        min(camera_source.DEFAULT_ESP32_TIMEOUT, max(0.1, float(max_wait)))
        if (
            not isinstance(max_wait, bool)
            and isinstance(max_wait, (int, float))
            and math.isfinite(float(max_wait))
            and float(max_wait) > 0.0
        )
        else camera_source.DEFAULT_ESP32_TIMEOUT
    )
    return _collect_stream_enrollment_frames(
        source_factory=lambda: camera_source.Esp32CameraSource(esp32_url, timeout=bounded_timeout),
        samples=samples,
        detector=detector,
        sample_interval=sample_interval,
        max_wait=max_wait,
        preview=preview,
        source_label="ESP32 camera",
        retry_camera_errors=True,
    )


def _cmd_enroll(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    if not args.consent:
        _eprint(
            "Error: Explicit participant consent (--consent) is required. "
            "Face crops are stored locally only under <data-root>/dataset/, never sent over MQTT, "
            "and can be permanently removed at any time with 'delete PERSON_ID --yes'."
        )
        return 1

    enrollment.validate_person_id(args.person_id)
    enrollment.validate_name(args.name)
    detector = recognition.HaarDetector()

    _eprint(
        f"[privacy] Storing grayscale face crops locally under {data_root / 'dataset' / args.person_id}. "
        "No images or display names are transmitted over MQTT."
    )

    esp32_url = getattr(args, "esp32_camera", None)
    if args.image:
        frames = []
        for image_path in args.image:
            with camera_source.ImageSource(image_path) as source:
                frame = source.read()
            if frame is not None:
                frames.append(frame)
    elif esp32_url is not None:
        try:
            frames = _collect_esp32_enrollment_frames(
                esp32_url=esp32_url,
                samples=args.samples,
                detector=detector,
                sample_interval=args.sample_interval,
                max_wait=args.max_wait,
                preview=not getattr(args, "no_preview", False),
            )
        except _EnrollmentCancelled as exc:
            _eprint(str(exc))
            return 1
    else:
        try:
            frames = _collect_webcam_enrollment_frames(
                webcam_index=args.webcam,
                samples=args.samples,
                detector=detector,
                sample_interval=args.sample_interval,
                max_wait=args.max_wait,
                preview=not getattr(args, "no_preview", False),
            )
        except _EnrollmentCancelled as exc:
            _eprint(str(exc))
            return 1

    count = enrollment.enroll_frames(
        root=data_root,
        person_id=args.person_id,
        name=args.name,
        frames=frames,
        detector=detector,
        consent=True,
    )
    if count == 0:
        _eprint("Error: No valid single-face crops detected; no participant record was created.")
        return 1

    print(
        f"Enrolled {count} face crop(s) for {args.person_id} ({args.name}). Run 'train' before recognition.",
        flush=True,
    )
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    people = enrollment.list_people(data_root)
    if not people:
        print("No enrolled participants.", flush=True)
        return 0

    for entry in people:
        pdir = enrollment.person_dir(data_root, entry["person_id"])
        sample_count = len(list(pdir.glob("*.png"))) if pdir.is_dir() else 0
        print(f"{entry['person_id']}\t{entry['name']}\t({sample_count} samples)", flush=True)
    return 0


def _cmd_delete(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    if not args.yes:
        _eprint("Error: Refusing to delete participant data without --yes confirmation.")
        return 1

    deleted = enrollment.delete_person(data_root, args.person_id)
    if not deleted:
        _eprint(f"Error: Participant not found: {args.person_id}")
        return 1

    print(
        f"Deleted participant {args.person_id} and invalidated trained model artifacts.",
        flush=True,
    )
    return 0


def _cmd_train(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    summary = training.train_model(data_root)
    print(
        f"Trained LBPH model for {summary['people_count']} participant(s) "
        f"using {summary['image_count']} image(s).",
        flush=True,
    )
    return 0


def _should_emit_webcam(
    pub_event: dict[str, Any],
    last_key: Optional[Tuple[str, Optional[str], int]],
    last_emit_time: float,
    now: float,
    dedup_seconds: float,
) -> Tuple[bool, Tuple[str, Optional[str], int]]:
    key = (pub_event["result"], pub_event["person_id"], pub_event["face_count"])
    if last_key is None or key != last_key:
        return True, key
    if (now - last_emit_time) >= dedup_seconds:
        return True, key
    return False, key


def _run_esp32_on_demand(
    *,
    data_root: Path,
    esp32_camera_url: str,
    camera_id: str,
    capture_interval: float,
    threshold: float,
    detector: Any,
    recognizer: Any,
    labels: Any,
    loaded_sig: Any,
    publisher: mqtt_output.MqttPublisher,
    active_publisher: Callable[[], Optional[mqtt_output.MqttPublisher]],
    bounded_wait: Callable[[], float],
) -> int:
    controller = scan_session.ScanSessionController(camera_id=camera_id)

    def _publish_scan_status(
        status: str,
        scan_id: str,
        cam_id: str,
        *,
        person_id: Optional[str] = None,
        wait_timeout: float = 0.0,
    ) -> bool:
        if person_id is not None:
            _eprint(
                f"[diag] scan_status={status} scan_id={scan_id} camera_id={cam_id} "
                f"person_id={person_id}"
            )
        else:
            _eprint(f"[diag] scan_status={status} scan_id={scan_id} camera_id={cam_id}")
        pub = active_publisher()
        if pub is None:
            return False
        return pub.publish_scan_status(
            status,
            scan_id,
            cam_id,
            person_id=person_id,
            wait_timeout=wait_timeout,
        )

    try:
        try:
            subscribed = bool(publisher.subscribe_scan_requests(controller.handle_command_bytes))
        except (ValueError, RuntimeError, OSError) as exc:
            return _emit_error(
                f"Failed to register private MQTT scan request subscription: {exc}",
                threshold=threshold,
                source=recognition.SOURCE_ESP32_CAMERA,
                publisher=active_publisher(),
                publish_wait=bounded_wait(),
            )
        if not subscribed:
            return _emit_error(
                f"Failed to subscribe to private MQTT scan request topic "
                f"{mqtt_output.TRUSTED_SCAN_REQUEST_TOPIC}; refusing to start on-demand mode.",
                threshold=threshold,
                source=recognition.SOURCE_ESP32_CAMERA,
                publisher=active_publisher(),
                publish_wait=bounded_wait(),
            )
        try:
            acknowledged = bool(
                publisher.wait_for_scan_subscription(timeout=DEFAULT_SCAN_SUBSCRIBE_TIMEOUT)
            )
        except (ValueError, RuntimeError, OSError) as exc:
            return _emit_error(
                f"Failed waiting for private MQTT scan request subscription acknowledgement: {exc}",
                threshold=threshold,
                source=recognition.SOURCE_ESP32_CAMERA,
                publisher=active_publisher(),
                publish_wait=bounded_wait(),
            )
        if not acknowledged:
            return _emit_error(
                f"Broker did not acknowledge private MQTT scan request subscription on "
                f"{mqtt_output.TRUSTED_SCAN_REQUEST_TOPIC}; refusing to start on-demand mode.",
                threshold=threshold,
                source=recognition.SOURCE_ESP32_CAMERA,
                publisher=active_publisher(),
                publish_wait=bounded_wait(),
            )

        _eprint(
            f"[diag] ESP32 on-demand recognition ready (camera_id={camera_id}, "
            f"request_topic={mqtt_output.TRUSTED_SCAN_REQUEST_TOPIC}, "
            f"status_topic={mqtt_output.TRUSTED_SCAN_STATUS_TOPIC}). Press Ctrl+C to stop."
        )

        while True:
            if training.model_signature(data_root) != loaded_sig:
                controller.fail_closed()
                return _emit_error(
                    "Trained model was invalidated or modified on disk; "
                    "stopping recognition until retrained/reloaded.",
                    threshold=threshold,
                    source=recognition.SOURCE_ESP32_CAMERA,
                    publisher=active_publisher(),
                    publish_wait=bounded_wait(),
                )

            publisher.maybe_heartbeat()

            scan = controller.wait_for_scan(timeout=scan_session.DEFAULT_IDLE_POLL_SECONDS)
            if controller.is_closed():
                return 1 if controller.is_model_failed else 0
            if scan is None:
                continue

            status = scan_session.execute_scan(
                scan,
                controller,
                camera_factory=lambda: camera_source.Esp32CameraSource(esp32_camera_url),
                detector=detector,
                recognizer=recognizer,
                labels=labels,
                threshold=threshold,
                capture_interval=capture_interval,
                emit_event=lambda ev: _emit_event(ev, publisher=active_publisher()),
                emit_error=lambda msg, seq: _emit_error(
                    msg,
                    threshold=threshold,
                    source=recognition.SOURCE_ESP32_CAMERA,
                    publisher=active_publisher(),
                    camera_id=scan.camera_id,
                    session_id=scan.session_id,
                    frame_seq=seq,
                    scan_id=scan.scan_id,
                ),
                publish_scan_status=_publish_scan_status,
                check_model_valid=lambda: training.model_signature(data_root) == loaded_sig,
                maybe_heartbeat=publisher.maybe_heartbeat,
            )
            if status == mqtt_output.SCAN_STATUS_MODEL_ERROR or controller.is_model_failed:
                return 1
    except KeyboardInterrupt:
        controller.close()
        _eprint("[diag] ESP32 on-demand recognition stopped by user.")
        return 0
    finally:
        controller.close()


def _cmd_recognize(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    esp32_camera_url = getattr(args, "esp32_camera", None)
    use_mqtt = bool(getattr(args, "mqtt", False))
    use_trusted_mqtt = bool(getattr(args, "trusted_mqtt", False))
    on_demand = bool(getattr(args, "on_demand", False))
    if use_mqtt and use_trusted_mqtt:
        _eprint("Error: --mqtt and --trusted-mqtt are mutually exclusive.")
        return 1
    if on_demand and (esp32_camera_url is None or not use_trusted_mqtt):
        _eprint("Error: --on-demand is only allowed with both --esp32-camera and --trusted-mqtt.")
        return 1

    if args.image is not None:
        source_name = "image"
    elif esp32_camera_url is not None:
        source_name = recognition.SOURCE_ESP32_CAMERA
    else:
        source_name = "webcam"

    try:
        threshold = recognition.validate_threshold(args.threshold)
        camera_id = recognition.validate_camera_id(
            getattr(args, "camera_id", DEFAULT_CAMERA_ID)
        )
        capture_interval = _validate_capture_interval(
            getattr(args, "capture_interval", DEFAULT_CAPTURE_INTERVAL)
        )
    except ValueError as exc:
        _eprint(f"Error: {exc}")
        return 1

    trusted_broker: Optional[str] = None
    trusted_user: Optional[str] = None
    trusted_password: Optional[str] = None
    trusted_ca_file: Optional[str] = None
    if use_trusted_mqtt:
        if esp32_camera_url is None:
            _eprint("Error: --trusted-mqtt is only allowed with --esp32-camera.")
            return 1
        try:
            trusted_broker = mqtt_output.validate_trusted_broker(args.broker)
            trusted_user, trusted_password, trusted_ca_file = mqtt_output.load_trusted_mqtt_env()
        except ValueError as exc:
            _eprint(f"Error: {exc}")
            return 1

    if esp32_camera_url is not None:
        try:
            camera_source.validate_esp32_capture_url(esp32_camera_url)
        except ValueError as exc:
            return _emit_error(
                str(exc),
                threshold=threshold,
                source=recognition.SOURCE_ESP32_CAMERA,
            )

    dedup_seconds = max(0.0, float(args.dedup_seconds))
    heartbeat_seconds = max(1.0, float(args.heartbeat_seconds))

    publisher: Optional[mqtt_output.MqttPublisher] = None
    mqtt_connected = False
    if use_trusted_mqtt:
        assert trusted_broker is not None
        assert trusted_user is not None
        assert trusted_password is not None
        try:
            publisher_kwargs: dict[str, Any] = {
                "broker": trusted_broker,
                "port": args.port,
                "heartbeat_interval": heartbeat_seconds,
                "topic": mqtt_output.TRUSTED_TOPIC,
                "username": trusted_user,
                "password": trusted_password,
            }
            if trusted_ca_file is not None:
                publisher_kwargs["ca_file"] = trusted_ca_file
            publisher = mqtt_output.MqttPublisher(**publisher_kwargs)
        except (ValueError, RuntimeError, OSError) as exc:
            _eprint(f"Error: Failed to initialize trusted MQTT publisher: {exc}")
            return 1
        finally:
            trusted_user = None
            trusted_password = None
            publisher_kwargs = {}

        mqtt_connected = bool(publisher.start(connect_timeout=2.0))
        if not mqtt_connected:
            publisher.close(send_offline=False, wait_timeout=0.0)
            _eprint(
                f"Error: Trusted MQTT broker {trusted_broker}:{args.port} unavailable or authentication failed; "
                "refusing to continue without authenticated private broker."
            )
            return 1
        publisher.publish_status("ONLINE", wait_timeout=0.0)
    elif use_mqtt:
        try:
            publisher_kwargs = {
                "broker": args.broker,
                "port": args.port,
            }
            if args.image is None:
                publisher_kwargs["heartbeat_interval"] = heartbeat_seconds
            publisher = mqtt_output.MqttPublisher(**publisher_kwargs)
            mqtt_connected = bool(publisher.start(connect_timeout=2.0))
            if mqtt_connected:
                publisher.publish_status(
                    "ONLINE",
                    wait_timeout=1.0 if args.image is not None else 0.0,
                )
        except (ValueError, RuntimeError) as exc:
            _eprint(f"[mqtt] Warning: {exc}; continuing stdout-only")
            publisher = None
            mqtt_connected = False

    def _active_publisher() -> Optional[mqtt_output.MqttPublisher]:
        if publisher is not None and getattr(publisher, "is_connected", mqtt_connected):
            return publisher
        return None

    def _bounded_wait() -> float:
        return 2.0 if _active_publisher() is not None else 0.0

    try:
        try:
            recognizer, labels = training.load_model(data_root)
        except (FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
            return _emit_error(
                str(exc),
                threshold=threshold,
                source=source_name,
                publisher=_active_publisher(),
                publish_wait=_bounded_wait(),
            )

        loaded_sig = training.model_signature(data_root)
        if loaded_sig is None:
            return _emit_error(
                "Trained model artifacts are unavailable.",
                threshold=threshold,
                source=source_name,
                publisher=_active_publisher(),
                publish_wait=_bounded_wait(),
            )

        try:
            detector = recognition.HaarDetector()
        except (FileNotFoundError, RuntimeError, OSError) as exc:
            return _emit_error(
                str(exc),
                threshold=threshold,
                source=source_name,
                publisher=_active_publisher(),
                publish_wait=_bounded_wait(),
            )

        if args.image is not None:
            try:
                with camera_source.ImageSource(args.image) as img_src:
                    frame = img_src.read()
            except (FileNotFoundError, camera_source.CameraSourceError, ValueError, OSError) as exc:
                return _emit_error(
                    str(exc),
                    threshold=threshold,
                    source="image",
                    publisher=_active_publisher(),
                    publish_wait=_bounded_wait(),
                )

            event = recognition.evaluate(
                frame=frame,
                detector=detector,
                recognizer=recognizer,
                labels=labels,
                threshold=threshold,
                source="image",
            )
            pub = _emit_event(
                event,
                publisher=_active_publisher(),
                publish_wait=_bounded_wait(),
            )
            return 0 if pub["result"] != recognition.STATUS_ERROR else 1

        if esp32_camera_url is not None:
            if on_demand:
                assert publisher is not None
                return _run_esp32_on_demand(
                    data_root=data_root,
                    esp32_camera_url=esp32_camera_url,
                    camera_id=camera_id,
                    capture_interval=capture_interval,
                    threshold=threshold,
                    detector=detector,
                    recognizer=recognizer,
                    labels=labels,
                    loaded_sig=loaded_sig,
                    publisher=publisher,
                    active_publisher=_active_publisher,
                    bounded_wait=_bounded_wait,
                )

            # ESP32-CAM OV3660 HTTP still-frame continuous recognition
            preview = not getattr(args, "no_preview", False)
            session_id = uuid.uuid4().hex
            frame_seq = 0
            window_opened = False

            try:
                with camera_source.Esp32CameraSource(esp32_camera_url) as cam:
                    if preview:
                        _eprint(
                            f"[diag] ESP32 camera recognition active (camera_id={camera_id}, "
                            f"session_id={session_id}). "
                            "Press Esc, Q, close preview window, or Ctrl+C to stop."
                        )
                    else:
                        _eprint(
                            f"[diag] ESP32 camera recognition active (camera_id={camera_id}, "
                            f"session_id={session_id}). Press Ctrl+C to stop."
                        )
                    try:
                        while True:
                            if training.model_signature(data_root) != loaded_sig:
                                frame_seq += 1
                                return _emit_error(
                                    "Trained model was invalidated or modified on disk; "
                                    "stopping recognition until retrained/reloaded.",
                                    threshold=threshold,
                                    source=recognition.SOURCE_ESP32_CAMERA,
                                    publisher=_active_publisher(),
                                    publish_wait=_bounded_wait(),
                                    camera_id=camera_id,
                                    session_id=session_id,
                                    frame_seq=frame_seq,
                                )

                            if publisher is not None:
                                publisher.maybe_heartbeat()

                            attempt_started = time.monotonic()
                            frame_seq += 1
                            frame = None
                            pub_event: Optional[dict[str, Any]] = None
                            read_error: Optional[str] = None

                            try:
                                frame = cam.read()
                            except (camera_source.CameraSourceError, OSError) as exc:
                                read_error = str(exc)
                            else:
                                if frame is None:
                                    read_error = "ESP32 camera returned no frame"

                            if read_error is not None:
                                _emit_error(
                                    read_error,
                                    threshold=threshold,
                                    source=recognition.SOURCE_ESP32_CAMERA,
                                    publisher=_active_publisher(),
                                    camera_id=camera_id,
                                    session_id=session_id,
                                    frame_seq=frame_seq,
                                )
                            else:
                                event = recognition.evaluate(
                                    frame=frame,
                                    detector=detector,
                                    recognizer=recognizer,
                                    labels=labels,
                                    threshold=threshold,
                                    source=recognition.SOURCE_ESP32_CAMERA,
                                    camera_id=camera_id,
                                    session_id=session_id,
                                    frame_seq=frame_seq,
                                )
                                pub_event = _emit_event(event, publisher=_active_publisher())

                            if preview and ((frame is not None and pub_event is not None) or window_opened):
                                try:
                                    if frame is not None and pub_event is not None:
                                        display = _draw_recognize_preview(frame, pub_event)
                                        cv2.imshow(RECOGNIZE_PREVIEW_WINDOW, display)
                                        if not window_opened:
                                            window_opened = True
                                            _eprint(
                                                f"[diag] Preview window '{RECOGNIZE_PREVIEW_WINDOW}' open. "
                                                "Press Esc, Q, close window, or Ctrl+C to stop."
                                            )
                                    raw_key = cv2.waitKey(RECOGNIZE_PREVIEW_WAIT_MS)
                                except _cv2_error_type() as exc:
                                    frame_seq += 1
                                    return _emit_error(
                                        f"ESP32 camera recognition preview UI failed ({exc}). "
                                        "Re-run with --no-preview for headless/scripted recognition.",
                                        threshold=threshold,
                                        source=recognition.SOURCE_ESP32_CAMERA,
                                        publisher=_active_publisher(),
                                        publish_wait=_bounded_wait(),
                                        camera_id=camera_id,
                                        session_id=session_id,
                                        frame_seq=frame_seq,
                                    )

                                stop_reason = _check_preview_stop(RECOGNIZE_PREVIEW_WINDOW, raw_key)
                                if stop_reason == "closed":
                                    _eprint("[diag] ESP32 camera recognition stopped (preview window closed).")
                                    return 0
                                if stop_reason == "key":
                                    _eprint("[diag] ESP32 camera recognition stopped by user.")
                                    return 0

                            elapsed = max(0.0, time.monotonic() - attempt_started)
                            remaining = capture_interval - elapsed
                            if remaining > 0.0:
                                time.sleep(remaining)
                    finally:
                        if window_opened:
                            try:
                                cv2.destroyWindow(RECOGNIZE_PREVIEW_WINDOW)
                            except _cv2_error_type():
                                pass
            except KeyboardInterrupt:
                _eprint("[diag] ESP32 camera recognition stopped by user.")
                return 0
            except (camera_source.CameraSourceError, ValueError, OSError) as exc:
                return _emit_error(
                    str(exc),
                    threshold=threshold,
                    source=recognition.SOURCE_ESP32_CAMERA,
                    publisher=_active_publisher(),
                    publish_wait=_bounded_wait(),
                )

        # Webcam streaming recognition
        preview = not getattr(args, "no_preview", False)
        last_key: Optional[Tuple[str, Optional[str], int]] = None
        last_emit_time = 0.0
        window_opened = False

        try:
            with camera_source.WebcamSource(args.webcam) as cam:
                if preview:
                    _eprint(
                        f"[diag] Webcam recognition active on index {args.webcam}. "
                        "Press Esc, Q, close preview window, or Ctrl+C to stop."
                    )
                else:
                    _eprint(f"[diag] Webcam recognition active on index {args.webcam}. Press Ctrl+C to stop.")
                try:
                    while True:
                        if training.model_signature(data_root) != loaded_sig:
                            return _emit_error(
                                "Trained model was invalidated or modified on disk; "
                                "stopping recognition until retrained/reloaded.",
                                threshold=threshold,
                                source="webcam",
                                publisher=_active_publisher(),
                                publish_wait=_bounded_wait(),
                            )

                        if publisher is not None:
                            publisher.maybe_heartbeat()

                        frame = cam.read()
                        event = recognition.evaluate(
                            frame=frame,
                            detector=detector,
                            recognizer=recognizer,
                            labels=labels,
                            threshold=threshold,
                            source="webcam",
                        )
                        pub = mqtt_output.public_event(event)
                        now = time.monotonic()
                        emit, key = _should_emit_webcam(pub, last_key, last_emit_time, now, dedup_seconds)
                        if emit:
                            _emit_event(event, publisher=_active_publisher())
                            last_key = key
                            last_emit_time = now

                        if preview:
                            try:
                                display = _draw_recognize_preview(frame, pub)
                                cv2.imshow(RECOGNIZE_PREVIEW_WINDOW, display)
                                if not window_opened:
                                    window_opened = True
                                    _eprint(
                                        f"[diag] Preview window '{RECOGNIZE_PREVIEW_WINDOW}' open. "
                                        "Press Esc, Q, close window, or Ctrl+C to stop."
                                    )
                                raw_key = cv2.waitKey(RECOGNIZE_PREVIEW_WAIT_MS)
                            except _cv2_error_type() as exc:
                                return _emit_error(
                                    f"Webcam recognition preview UI failed ({exc}). "
                                    "Re-run with --no-preview for headless/scripted recognition.",
                                    threshold=threshold,
                                    source="webcam",
                                    publisher=_active_publisher(),
                                    publish_wait=_bounded_wait(),
                                )

                            if _is_preview_window_closed(RECOGNIZE_PREVIEW_WINDOW):
                                _eprint("[diag] Webcam recognition stopped (preview window closed).")
                                return 0

                            pressed = (raw_key & 0xFF) if isinstance(raw_key, int) and raw_key >= 0 else -1
                            if pressed in (27, ord("q"), ord("Q")):
                                _eprint("[diag] Webcam recognition stopped by user.")
                                return 0
                        else:
                            time.sleep(0.03)
                finally:
                    if window_opened:
                        try:
                            cv2.destroyWindow(RECOGNIZE_PREVIEW_WINDOW)
                        except _cv2_error_type():
                            pass
        except KeyboardInterrupt:
            _eprint("[diag] Webcam recognition stopped by user.")
            return 0
        except (camera_source.CameraSourceError, ValueError, OSError) as exc:
            return _emit_error(
                str(exc),
                threshold=threshold,
                source="webcam",
                publisher=_active_publisher(),
                publish_wait=_bounded_wait(),
            )
    finally:
        if publisher is not None:
            publisher.close(send_offline=True, wait_timeout=1.0)


def _cmd_mqtt_test(args: argparse.Namespace) -> int:
    ok, event = mqtt_output.run_mqtt_test(
        broker=args.broker,
        port=args.port,
        dry_run=args.dry_run,
        timeout=args.timeout,
    )
    print(mqtt_output.serialize_json(event), file=sys.stdout, flush=True)
    if args.dry_run:
        _eprint(
            f"[diag] Dry run only (no network): topic={mqtt_output.DEFAULT_TOPIC} "
            f"broker={args.broker}:{args.port}"
        )
        return 0
    if not ok:
        _eprint(
            f"Error: Failed to publish test event to {args.broker}:{args.port} "
            f"on topic {mqtt_output.DEFAULT_TOPIC} within {args.timeout:.1f}s."
        )
        return 1
    _eprint(
        f"[diag] Published synthetic face_event to {args.broker}:{args.port} "
        f"topic={mqtt_output.DEFAULT_TOPIC}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    shared_root = argparse.ArgumentParser(add_help=False)
    shared_root.add_argument(
        "--data-root",
        default=argparse.SUPPRESS,
        help=f"Root folder for local dataset/ and models/ (default: {DEFAULT_DATA_ROOT})",
    )

    parser = argparse.ArgumentParser(
        prog="face-ai",
        description="Local SmartLock W12 face recognition pipeline (enrollment, training, recognition, MQTT).",
    )
    parser.add_argument(
        "--data-root",
        default=str(DEFAULT_DATA_ROOT),
        help=f"Root folder for local dataset/ and models/ (default: {DEFAULT_DATA_ROOT})",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # enroll
    p_enroll = subparsers.add_parser("enroll", parents=[shared_root], help="Enroll a participant locally")
    p_enroll.add_argument("person_id", help="Pseudonymous participant ID (ASCII letters/digits/_/-)")
    p_enroll.add_argument("--name", required=True, help="Local participant display name")
    p_enroll.add_argument(
        "--consent",
        action="store_true",
        help="Confirm explicit participant consent for local-only face storage",
    )
    enroll_src = p_enroll.add_mutually_exclusive_group(required=True)
    enroll_src.add_argument("--image", action="append", metavar="FILE", help="Input image path (repeatable)")
    enroll_src.add_argument("--webcam", type=int, metavar="INDEX", help="Webcam index for sampling")
    enroll_src.add_argument(
        "--esp32-camera",
        metavar="URL",
        help="ESP32-CAM HTTP /capture URL for sampling (private IPv4 or loopback)",
    )
    p_enroll.add_argument(
        "--samples",
        type=int,
        default=DEFAULT_ENROLL_SAMPLES,
        help=f"Number of independent webcam samples to capture (default: {DEFAULT_ENROLL_SAMPLES})",
    )
    p_enroll.add_argument(
        "--sample-interval",
        type=float,
        default=DEFAULT_ENROLL_INTERVAL,
        help=f"Minimum seconds between webcam samples (default: {DEFAULT_ENROLL_INTERVAL})",
    )
    p_enroll.add_argument(
        "--max-wait",
        type=float,
        default=DEFAULT_ENROLL_MAX_WAIT,
        help=(
            "Maximum seconds to wait for preview confirmation and, separately, "
            f"for webcam sampling after confirmation (default: {DEFAULT_ENROLL_MAX_WAIT})"
        ),
    )
    p_enroll.add_argument(
        "--no-preview",
        action="store_true",
        help="Disable live OpenCV preview window and collect webcam samples automatically (for scripts/headless)",
    )

    # list
    subparsers.add_parser("list", parents=[shared_root], help="List locally enrolled participants")

    # delete
    p_delete = subparsers.add_parser("delete", parents=[shared_root], help="Delete a participant and invalidate model")
    p_delete.add_argument("person_id", help="Participant ID to remove")
    p_delete.add_argument("--yes", action="store_true", help="Confirm permanent local deletion")

    # train
    subparsers.add_parser("train", parents=[shared_root], help="Train LBPH model from local dataset")

    # recognize
    p_rec = subparsers.add_parser(
        "recognize",
        parents=[shared_root],
        help="Recognize face(s) from image, webcam, or ESP32 camera",
    )
    rec_src = p_rec.add_mutually_exclusive_group(required=True)
    rec_src.add_argument("--image", metavar="FILE", help="Single image path")
    rec_src.add_argument("--webcam", type=int, metavar="INDEX", help="Webcam device index")
    rec_src.add_argument(
        "--esp32-camera",
        metavar="URL",
        help="ESP32-CAM HTTP /capture URL (private IPv4 or loopback)",
    )
    p_rec.add_argument(
        "--camera-id",
        default=DEFAULT_CAMERA_ID,
        help=f"Short ASCII camera identity for ESP32 camera events (default: {DEFAULT_CAMERA_ID})",
    )
    p_rec.add_argument(
        "--capture-interval",
        type=float,
        default=DEFAULT_CAPTURE_INTERVAL,
        help=f"Seconds between ESP32 camera capture attempts (default: {DEFAULT_CAPTURE_INTERVAL})",
    )
    p_rec.add_argument(
        "--threshold",
        type=float,
        default=recognition.DEFAULT_THRESHOLD,
        help=f"Positive finite LBPH distance threshold; smaller is closer (default: {recognition.DEFAULT_THRESHOLD})",
    )
    mqtt_mode = p_rec.add_mutually_exclusive_group()
    mqtt_mode.add_argument("--mqtt", action="store_true", help="Also publish sanitized events to MQTT")
    mqtt_mode.add_argument(
        "--trusted-mqtt",
        action="store_true",
        help=(
            "Publish sanitized ESP32 camera events to an authenticated private-LAN/loopback "
            "IPv4 MQTT broker on smartlock/group23/private/face_event"
        ),
    )
    p_rec.add_argument("--broker", default=mqtt_output.DEFAULT_BROKER, help="MQTT broker host")
    p_rec.add_argument("--port", type=int, default=mqtt_output.DEFAULT_PORT, help="MQTT broker port")
    p_rec.add_argument(
        "--dedup-seconds",
        type=float,
        default=DEFAULT_DEDUP_SECONDS,
        help=f"Suppress identical webcam results for this interval in seconds (default: {DEFAULT_DEDUP_SECONDS})",
    )
    p_rec.add_argument(
        "--heartbeat-seconds",
        type=float,
        default=mqtt_output.DEFAULT_HEARTBEAT_INTERVAL,
        help=f"MQTT ONLINE heartbeat interval in seconds (default: {mqtt_output.DEFAULT_HEARTBEAT_INTERVAL})",
    )
    p_rec.add_argument(
        "--no-preview",
        action="store_true",
        help="Disable live OpenCV preview window during webcam recognition (for scripts/headless)",
    )
    p_rec.add_argument(
        "--on-demand",
        action="store_true",
        help=(
            "Wait idle for private MQTT scan requests on smartlock/group23/private/face_scan/request "
            "without OpenCV GUI (requires both --esp32-camera and --trusted-mqtt)"
        ),
    )

    # mqtt-test
    p_mqtt = subparsers.add_parser("mqtt-test", parents=[shared_root], help="Emit or publish a synthetic face_event")
    p_mqtt.add_argument("--dry-run", action="store_true", help="Validate and print synthetic event without network")
    p_mqtt.add_argument("--broker", default=mqtt_output.DEFAULT_BROKER, help="MQTT broker host")
    p_mqtt.add_argument("--port", type=int, default=mqtt_output.DEFAULT_PORT, help="MQTT broker port")
    p_mqtt.add_argument("--timeout", type=float, default=5.0, help="Bounded network wait in seconds (default: 5.0)")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    dispatch = {
        "enroll": _cmd_enroll,
        "list": _cmd_list,
        "delete": _cmd_delete,
        "train": _cmd_train,
        "recognize": _cmd_recognize,
        "mqtt-test": _cmd_mqtt_test,
    }
    handler = dispatch[args.command]
    try:
        return handler(args)
    except KeyboardInterrupt:
        _eprint("[diag] Interrupted by user.")
        return 130
    except (ValueError, FileNotFoundError, TimeoutError, camera_source.CameraSourceError, RuntimeError, OSError) as exc:
        _eprint(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
