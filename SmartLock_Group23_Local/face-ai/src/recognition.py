"""Haar face detection, crop normalization, and LBPH recognition evaluation."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re
from typing import Any, Mapping, Optional, Sequence, Tuple, Union

import cv2
import numpy as np

CROP_SIZE: Tuple[int, int] = (128, 128)
DEFAULT_THRESHOLD: float = 65.0

STATUS_RECOGNIZED = "RECOGNIZED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_NO_FACE = "NO_FACE"
STATUS_MULTIPLE_FACES = "MULTIPLE_FACES"
STATUS_ERROR = "ERROR"

SOURCE_ESP32_CAMERA = "esp32_camera"
DEFAULT_CAMERA_ID = "ov3660"
MAX_FRAME_SEQ: int = 9007199254740991
CAMERA_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
SESSION_ID_PATTERN = re.compile(r"^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$")
SCAN_ID_PATTERN = re.compile(r"^[0-9a-f]{24,32}$")

VALID_SOURCES = ("image", "webcam", "test", SOURCE_ESP32_CAMERA)
VALID_STATUSES = (
    STATUS_RECOGNIZED,
    STATUS_UNKNOWN,
    STATUS_NO_FACE,
    STATUS_MULTIPLE_FACES,
    STATUS_ERROR,
)


def utc_now_iso() -> str:
    """Return current UTC time formatted as ISO 8601 with trailing Z."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def validate_threshold(threshold: float) -> float:
    """Validate that threshold is a finite positive number."""
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ValueError(f"Threshold must be a finite positive number, got: {threshold!r}")
    value = float(threshold)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"Threshold must be a finite positive number, got: {threshold!r}")
    return value


def validate_source(source: str) -> str:
    """Validate that source matches the face_event contract."""
    if not isinstance(source, str) or source not in VALID_SOURCES:
        raise ValueError(f"Invalid source {source!r}; expected one of {VALID_SOURCES}")
    return source


def validate_camera_id(camera_id: Any) -> str:
    """Validate a short ASCII-safe camera identity."""
    if not isinstance(camera_id, str) or not CAMERA_ID_PATTERN.fullmatch(camera_id):
        raise ValueError(
            "camera_id must be 1-32 ASCII characters matching [A-Za-z0-9][A-Za-z0-9_-]*"
        )
    return camera_id


def validate_session_id(session_id: Any) -> str:
    """Validate a lowercase 32-character hexadecimal UUID4 session identifier."""
    if not isinstance(session_id, str) or not SESSION_ID_PATTERN.fullmatch(session_id):
        raise ValueError("session_id must be a 32-character lowercase hexadecimal UUID4 string")
    return session_id


def validate_scan_id(scan_id: Any) -> str:
    """Validate a 24-32 character lowercase hexadecimal scan identifier."""
    if (
        not isinstance(scan_id, str)
        or "\n" in scan_id
        or "\r" in scan_id
        or not SCAN_ID_PATTERN.fullmatch(scan_id)
    ):
        raise ValueError("scan_id must be a 24-32 character lowercase hexadecimal string")
    return scan_id


def validate_frame_seq(frame_seq: Any) -> int:
    """Validate a strictly positive JavaScript-safe integer frame sequence number."""
    if (
        isinstance(frame_seq, bool)
        or not isinstance(frame_seq, int)
        or frame_seq < 1
        or frame_seq > MAX_FRAME_SEQ
    ):
        raise ValueError(
            f"frame_seq must be a positive integer <= {MAX_FRAME_SEQ}, got: {frame_seq!r}"
        )
    return frame_seq


def _attach_esp32_metadata(
    event: dict[str, Any],
    source: str,
    camera_id: Optional[str],
    session_id: Optional[str],
    frame_seq: Optional[int],
    scan_id: Optional[str] = None,
) -> dict[str, Any]:
    if source != SOURCE_ESP32_CAMERA:
        return event
    provided = (camera_id is not None, session_id is not None, frame_seq is not None)
    if any(provided) and not all(provided):
        raise ValueError(
            "esp32_camera metadata requires camera_id, session_id, and frame_seq together"
        )
    if all(provided):
        event["camera_id"] = validate_camera_id(camera_id)
        event["session_id"] = validate_session_id(session_id)
        event["frame_seq"] = validate_frame_seq(frame_seq)
    if scan_id is not None:
        event["scan_id"] = validate_scan_id(scan_id)
    return event


def to_grayscale(image: Any) -> np.ndarray:
    """Validate an image array and return a contiguous 2D uint8 grayscale copy."""
    if not isinstance(image, np.ndarray):
        raise ValueError("Image must be a numpy ndarray")
    if image.size == 0:
        raise ValueError("Image must not be empty")
    if image.dtype != np.uint8:
        raise ValueError(f"Image dtype must be uint8, got: {image.dtype}")

    if image.ndim == 2:
        gray = image
    elif image.ndim == 3:
        channels = image.shape[2]
        if channels == 1:
            gray = image[:, :, 0]
        elif channels == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        elif channels == 4:
            gray = cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
        else:
            raise ValueError(f"Unsupported channel count: {channels}")
    else:
        raise ValueError(f"Unsupported image dimensions: {image.ndim}")

    if gray.shape[0] <= 0 or gray.shape[1] <= 0:
        raise ValueError("Image has zero width or height")
    return np.ascontiguousarray(gray, dtype=np.uint8)


def normalize_crop(crop: np.ndarray) -> np.ndarray:
    """Normalize a face crop to 128x128 grayscale and equalize histogram ONCE."""
    gray = to_grayscale(crop)
    height, width = gray.shape[:2]
    interp = cv2.INTER_AREA if (width > CROP_SIZE[0] or height > CROP_SIZE[1]) else cv2.INTER_LINEAR
    resized = cv2.resize(gray, CROP_SIZE, interpolation=interp)
    return cv2.equalizeHist(resized)


class HaarDetector:
    """Frontal face detector using OpenCV's bundled Haar cascade."""

    def __init__(
        self,
        cascade_path: Optional[Union[str, Path]] = None,
        scale_factor: float = 1.1,
        min_neighbors: int = 5,
        min_size: Tuple[int, int] = (30, 30),
    ) -> None:
        if cascade_path is None:
            cascade_file = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        else:
            cascade_file = Path(cascade_path)

        if not cascade_file.is_file():
            raise FileNotFoundError(f"Haar cascade file not found: {cascade_file}")

        classifier = cv2.CascadeClassifier(str(cascade_file))
        if classifier.empty():
            raise RuntimeError(f"Failed to load Haar cascade from: {cascade_file}")

        self.cascade_path = cascade_file
        self.scale_factor = float(scale_factor)
        self.min_neighbors = int(min_neighbors)
        self.min_size = (int(min_size[0]), int(min_size[1]))
        self._classifier = classifier

    def detect(self, frame: np.ndarray) -> list[np.ndarray]:
        """Return a list of raw 2D uint8 grayscale face crops from frame."""
        gray = to_grayscale(frame)
        height, width = gray.shape[:2]
        if width < self.min_size[0] or height < self.min_size[1]:
            return []
        if int(gray.max()) == int(gray.min()):
            return []

        rects = self._classifier.detectMultiScale(
            gray,
            scaleFactor=self.scale_factor,
            minNeighbors=self.min_neighbors,
            minSize=self.min_size,
        )
        if rects is None or len(rects) == 0:
            return []

        ordered = sorted(
            ((int(x), int(y), int(w), int(h)) for (x, y, w, h) in rects),
            key=lambda box: (box[0], box[1], box[2], box[3]),
        )
        crops: list[np.ndarray] = []
        for x, y, w, h in ordered:
            if w <= 0 or h <= 0:
                continue
            crop = gray[y : y + h, x : x + w]
            if crop.size > 0:
                crops.append(crop.copy())
        return crops


def make_error_event(
    threshold: float = DEFAULT_THRESHOLD,
    source: str = "test",
    face_count: int = 0,
    *,
    camera_id: Optional[str] = None,
    session_id: Optional[str] = None,
    frame_seq: Optional[int] = None,
    scan_id: Optional[str] = None,
) -> dict[str, Any]:
    """Construct a contract-compliant ERROR face_event dictionary."""
    valid_threshold = validate_threshold(threshold)
    valid_source = validate_source(source)
    count = int(face_count) if (not isinstance(face_count, bool) and isinstance(face_count, int) and face_count >= 0) else 0
    event: dict[str, Any] = {
        "type": "face_event",
        "timestamp": utc_now_iso(),
        "source": valid_source,
        "result": STATUS_ERROR,
        "person_id": None,
        "distance": None,
        "threshold": valid_threshold,
        "face_count": count,
        "door_action": "NONE",
    }
    return _attach_esp32_metadata(
        event,
        source=valid_source,
        camera_id=camera_id,
        session_id=session_id,
        frame_seq=frame_seq,
        scan_id=scan_id,
    )


def evaluate(
    frame: Any,
    detector: Any,
    recognizer: Any,
    labels: Mapping[int, Mapping[str, Any]],
    threshold: float = DEFAULT_THRESHOLD,
    source: str = "test",
    *,
    camera_id: Optional[str] = None,
    session_id: Optional[str] = None,
    frame_seq: Optional[int] = None,
    scan_id: Optional[str] = None,
) -> dict[str, Any]:
    """Run face detection and LBPH recognition on a single frame."""
    valid_threshold = validate_threshold(threshold)
    valid_source = validate_source(source)
    if valid_source == SOURCE_ESP32_CAMERA:
        provided = (camera_id is not None, session_id is not None, frame_seq is not None)
        if any(provided) and not all(provided):
            raise ValueError(
                "esp32_camera metadata requires camera_id, session_id, and frame_seq together"
            )
        valid_camera_id = validate_camera_id(camera_id) if all(provided) else None
        valid_session_id = validate_session_id(session_id) if all(provided) else None
        valid_frame_seq = validate_frame_seq(frame_seq) if all(provided) else None
        valid_scan_id = validate_scan_id(scan_id) if scan_id is not None else None
    else:
        valid_camera_id = None
        valid_session_id = None
        valid_frame_seq = None
        valid_scan_id = None

    def _finish(event: dict[str, Any]) -> dict[str, Any]:
        return _attach_esp32_metadata(
            event,
            source=valid_source,
            camera_id=valid_camera_id,
            session_id=valid_session_id,
            frame_seq=valid_frame_seq,
            scan_id=valid_scan_id,
        )

    def _error(face_count: int) -> dict[str, Any]:
        return make_error_event(
            threshold=valid_threshold,
            source=valid_source,
            face_count=face_count,
            camera_id=valid_camera_id,
            session_id=valid_session_id,
            frame_seq=valid_frame_seq,
            scan_id=valid_scan_id,
        )

    if frame is None or detector is None:
        return _error(0)

    try:
        crops: Sequence[np.ndarray] = detector.detect(frame)
    except Exception:
        return _error(0)

    if not isinstance(crops, (list, tuple)):
        return _error(0)

    face_count = len(crops)
    if face_count == 0:
        return _finish(
            {
                "type": "face_event",
                "timestamp": utc_now_iso(),
                "source": valid_source,
                "result": STATUS_NO_FACE,
                "person_id": None,
                "distance": None,
                "threshold": valid_threshold,
                "face_count": 0,
                "door_action": "NONE",
            }
        )

    if face_count > 1:
        return _finish(
            {
                "type": "face_event",
                "timestamp": utc_now_iso(),
                "source": valid_source,
                "result": STATUS_MULTIPLE_FACES,
                "person_id": None,
                "distance": None,
                "threshold": valid_threshold,
                "face_count": face_count,
                "door_action": "NONE",
            }
        )

    if recognizer is None or not isinstance(labels, Mapping) or len(labels) == 0:
        return _error(1)

    try:
        normalized = normalize_crop(crops[0])
        predicted_label, raw_distance = recognizer.predict(normalized)
    except Exception:
        return _error(1)

    if isinstance(raw_distance, bool) or not isinstance(raw_distance, (int, float)):
        return _error(1)
    distance = float(raw_distance)
    if not math.isfinite(distance) or distance < 0.0:
        return _error(1)

    try:
        label_id = int(predicted_label)
    except (TypeError, ValueError):
        return _error(1)

    label_entry = labels.get(label_id)
    if not isinstance(label_entry, Mapping):
        return _error(1)

    person_id = label_entry.get("person_id")
    if not isinstance(person_id, str) or not person_id:
        return _error(1)

    if distance <= valid_threshold:
        event: dict[str, Any] = {
            "type": "face_event",
            "timestamp": utc_now_iso(),
            "source": valid_source,
            "result": STATUS_RECOGNIZED,
            "person_id": person_id,
            "distance": distance,
            "threshold": valid_threshold,
            "face_count": 1,
            "door_action": "NONE",
        }
        display_name = label_entry.get("name")
        if isinstance(display_name, str) and display_name.strip():
            event["display_name"] = display_name.strip()
        return _finish(event)

    return _finish(
        {
            "type": "face_event",
            "timestamp": utc_now_iso(),
            "source": valid_source,
            "result": STATUS_UNKNOWN,
            "person_id": None,
            "distance": distance,
            "threshold": valid_threshold,
            "face_count": 1,
            "door_action": "NONE",
        }
    )
