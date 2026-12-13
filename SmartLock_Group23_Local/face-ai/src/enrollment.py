"""Local participant enrollment, listing, deletion, and dataset storage."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Iterable, Union

import cv2
import numpy as np

import recognition

PERSON_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(0, 10)),
        *(f"LPT{i}" for i in range(0, 10)),
    }
)
PERSON_META_FILENAME = "person.json"
MODEL_FILENAME = "lbph.yml"
LABELS_FILENAME = "labels.json"


def validate_person_id(person_id: Any) -> str:
    """Validate a pseudonymous person_id that is safe on Windows and MQTT."""
    if not isinstance(person_id, str):
        raise ValueError("person_id must be a string")
    if not PERSON_ID_PATTERN.fullmatch(person_id):
        raise ValueError(
            "person_id must be 1-64 ASCII characters matching [A-Za-z0-9][A-Za-z0-9_-]*"
        )
    if person_id.upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError(f"person_id {person_id!r} is a reserved Windows device name")
    return person_id


def validate_name(name: Any) -> str:
    """Validate a local participant display name."""
    if not isinstance(name, str):
        raise ValueError("Participant name must be a string")
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 120:
        raise ValueError("Participant name must be between 1 and 120 non-whitespace characters")
    if not all(ch.isprintable() for ch in cleaned):
        raise ValueError("Participant name must contain only printable characters")
    return cleaned


def dataset_dir(root: Union[str, Path]) -> Path:
    return Path(root) / "dataset"


def models_dir(root: Union[str, Path]) -> Path:
    return Path(root) / "models"


def person_dir(root: Union[str, Path], person_id: str) -> Path:
    valid_id = validate_person_id(person_id)
    base = dataset_dir(root)
    candidate = base / valid_id
    if candidate.resolve().parent != base.resolve():
        raise ValueError(f"Unsafe person_id path resolution: {person_id!r}")
    return candidate


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Atomically write raw bytes to target using a temp file in the same directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def atomic_write_json(target: Path, payload: Any) -> None:
    """Atomically write finite UTF-8 JSON to target."""
    encoded = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False).encode("utf-8")
    atomic_write_bytes(target, encoded)


def invalidate_model(root: Union[str, Path]) -> bool:
    """Delete persisted model/label artifacts when enrollment changes."""
    mdir = models_dir(root)
    removed = False
    for filename in (MODEL_FILENAME, LABELS_FILENAME):
        artifact = mdir / filename
        if artifact.exists():
            try:
                artifact.unlink()
                removed = True
            except OSError:
                pass
    return removed


def _next_sample_index(pdir: Path) -> int:
    highest = 0
    if pdir.is_dir():
        for png in pdir.glob("sample_*.png"):
            stem_tail = png.stem[len("sample_") :]
            if stem_tail.isdigit():
                highest = max(highest, int(stem_tail))
    return highest + 1


def enroll_frames(
    root: Union[str, Path],
    person_id: str,
    name: str,
    frames: Iterable[Any],
    detector: Any,
    consent: bool = False,
) -> int:
    """Enroll single-face grayscale crops for a participant with explicit consent."""
    if consent is not True:
        raise ValueError("Explicit consent (consent=True) is required before enrolling face data")

    valid_id = validate_person_id(person_id)
    clean_name = validate_name(name)
    if detector is None or not callable(getattr(detector, "detect", None)):
        raise ValueError("A detector with a callable detect(frame) method is required")

    valid_crops: list[np.ndarray] = []
    for frame in frames:
        if frame is None:
            continue
        try:
            crops = detector.detect(frame)
        except Exception:
            continue
        if not isinstance(crops, (list, tuple)) or len(crops) != 1:
            continue
        try:
            gray_crop = recognition.to_grayscale(crops[0])
        except ValueError:
            continue
        if gray_crop.shape[0] <= 0 or gray_crop.shape[1] <= 0:
            continue
        valid_crops.append(gray_crop)

    if not valid_crops:
        return 0

    pdir = person_dir(root, valid_id)
    pdir.mkdir(parents=True, exist_ok=True)

    next_index = _next_sample_index(pdir)
    for crop in valid_crops:
        ok, encoded = cv2.imencode(".png", crop)
        if not ok:
            raise RuntimeError("Failed to encode face crop to PNG")
        while True:
            png_path = pdir / f"sample_{next_index:04d}.png"
            next_index += 1
            if not png_path.exists():
                break
        atomic_write_bytes(png_path, encoded.tobytes())

    now_iso = recognition.utc_now_iso()
    meta_path = pdir / PERSON_META_FILENAME
    created_at = now_iso
    if meta_path.is_file():
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("created_at"), str):
                created_at = existing["created_at"]
        except (OSError, json.JSONDecodeError):
            pass

    metadata = {
        "person_id": valid_id,
        "name": clean_name,
        "consent": True,
        "created_at": created_at,
        "updated_at": now_iso,
    }
    atomic_write_json(meta_path, metadata)
    invalidate_model(root)
    return len(valid_crops)


def list_people(root: Union[str, Path]) -> list[dict[str, str]]:
    """Return sorted enrolled participants as dicts containing person_id and name."""
    base = dataset_dir(root)
    if not base.is_dir():
        return []

    people: list[dict[str, str]] = []
    for entry in sorted(base.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        try:
            valid_id = validate_person_id(entry.name)
        except ValueError:
            continue
        meta_path = entry / PERSON_META_FILENAME
        if not meta_path.is_file():
            continue
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        if raw.get("person_id") != valid_id or raw.get("consent") is not True:
            continue
        try:
            clean_name = validate_name(raw.get("name"))
        except ValueError:
            continue
        people.append({"person_id": valid_id, "name": clean_name})
    return people


def delete_person(root: Union[str, Path], person_id: str) -> bool:
    """Delete a participant's local dataset directory and invalidate trained model artifacts."""
    pdir = person_dir(root, person_id)
    if not pdir.exists():
        return False
    shutil.rmtree(pdir)
    invalidate_model(root)
    return True

