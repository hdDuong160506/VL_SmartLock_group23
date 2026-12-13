"""LBPH model training, coherent persistence, loading, and invalidation checks."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional, Tuple, Union
import uuid

import cv2
import numpy as np

import enrollment
import recognition

MIN_IMAGES_PER_PERSON = 3
MODEL_FILENAME = enrollment.MODEL_FILENAME
LABELS_FILENAME = enrollment.LABELS_FILENAME


def _create_lbph_recognizer() -> Any:
    if not hasattr(cv2, "face") or not hasattr(cv2.face, "LBPHFaceRecognizer_create"):
        raise RuntimeError(
            "cv2.face.LBPHFaceRecognizer_create is unavailable; install opencv-contrib-python>=4.12,<5"
        )
    return cv2.face.LBPHFaceRecognizer_create()


def model_paths(root: Union[str, Path]) -> Tuple[Path, Path]:
    mdir = enrollment.models_dir(root)
    return mdir / MODEL_FILENAME, mdir / LABELS_FILENAME


def model_signature(root: Union[str, Path]) -> Optional[Tuple[int, int, int, int]]:
    """Return an artifact timestamp/size signature, or None if either artifact is missing."""
    model_path, labels_path = model_paths(root)
    try:
        m_stat = model_path.stat()
        l_stat = labels_path.stat()
    except OSError:
        return None
    if m_stat.st_size <= 0 or l_stat.st_size <= 0:
        return None
    return (m_stat.st_mtime_ns, m_stat.st_size, l_stat.st_mtime_ns, l_stat.st_size)


def _read_grayscale_png(path: Path) -> Optional[np.ndarray]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    buf = np.frombuffer(raw, dtype=np.uint8)
    image = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    if image is None or image.size == 0:
        return None
    return image


def train_model(root: Union[str, Path]) -> dict[str, Any]:
    """Train LBPH recognizer on local enrolled dataset and persist model + labels atomically."""
    base = enrollment.dataset_dir(root)
    if not base.is_dir():
        enrollment.invalidate_model(root)
        raise ValueError(f"Dataset directory does not exist: {base}")

    person_dirs = [entry for entry in sorted(base.iterdir(), key=lambda p: p.name) if entry.is_dir()]
    if not person_dirs:
        enrollment.invalidate_model(root)
        raise ValueError("No enrolled participants found in dataset")

    train_images: list[np.ndarray] = []
    train_labels: list[int] = []
    labels_payload: dict[str, dict[str, str]] = {}

    for label_id, pdir in enumerate(person_dirs):
        try:
            valid_id = enrollment.validate_person_id(pdir.name)
        except ValueError as exc:
            enrollment.invalidate_model(root)
            raise ValueError(f"Invalid participant directory {pdir.name!r}: {exc}") from exc

        meta_path = pdir / enrollment.PERSON_META_FILENAME
        if not meta_path.is_file():
            enrollment.invalidate_model(root)
            raise ValueError(f"Missing {enrollment.PERSON_META_FILENAME} for participant {valid_id!r}")

        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            enrollment.invalidate_model(root)
            raise ValueError(f"Invalid metadata JSON for participant {valid_id!r}: {exc}") from exc

        if not isinstance(meta, dict) or meta.get("person_id") != valid_id:
            enrollment.invalidate_model(root)
            raise ValueError(f"Mismatched person_id in metadata for participant {valid_id!r}")
        if meta.get("consent") is not True:
            enrollment.invalidate_model(root)
            raise ValueError(f"Missing explicit consent record for participant {valid_id!r}")

        try:
            clean_name = enrollment.validate_name(meta.get("name"))
        except ValueError as exc:
            enrollment.invalidate_model(root)
            raise ValueError(f"Invalid name for participant {valid_id!r}: {exc}") from exc

        valid_crops: list[np.ndarray] = []
        for png_path in sorted(pdir.glob("*.png"), key=lambda p: p.name):
            raw_gray = _read_grayscale_png(png_path)
            if raw_gray is None:
                continue
            try:
                normalized = recognition.normalize_crop(raw_gray)
            except ValueError:
                continue
            valid_crops.append(normalized)

        if len(valid_crops) < MIN_IMAGES_PER_PERSON:
            enrollment.invalidate_model(root)
            raise ValueError(
                f"Participant {valid_id!r} has {len(valid_crops)} valid image(s); "
                f"at least {MIN_IMAGES_PER_PERSON} required"
            )

        train_images.extend(valid_crops)
        train_labels.extend([label_id] * len(valid_crops))
        labels_payload[str(label_id)] = {"person_id": valid_id, "name": clean_name}

    recognizer = _create_lbph_recognizer()
    recognizer.train(train_images, np.array(train_labels, dtype=np.int32))

    model_path, labels_path = model_paths(root)
    model_path.parent.mkdir(parents=True, exist_ok=True)

    # Keep .yml suffix on temp file so OpenCV FileStorage selects YAML format.
    tmp_model_path = model_path.parent / f".lbph.{uuid.uuid4().hex}.yml"
    try:
        recognizer.write(str(tmp_model_path))
        if not tmp_model_path.is_file() or tmp_model_path.stat().st_size == 0:
            raise RuntimeError("LBPH model serialization produced an empty file")
        model_sha256 = hashlib.sha256(tmp_model_path.read_bytes()).hexdigest()
        os.replace(tmp_model_path, model_path)
    except Exception:
        if tmp_model_path.exists():
            try:
                tmp_model_path.unlink()
            except OSError:
                pass
        enrollment.invalidate_model(root)
        raise

    try:
        enrollment.atomic_write_json(
            labels_path,
            {
                "version": 1,
                "trained_at": recognition.utc_now_iso(),
                "model_sha256": model_sha256,
                "labels": labels_payload,
            },
        )
    except Exception:
        enrollment.invalidate_model(root)
        raise

    return {
        "people_count": len(labels_payload),
        "image_count": len(train_images),
        "model_path": str(model_path),
        "labels_path": str(labels_path),
    }


def load_model(root: Union[str, Path]) -> Tuple[Any, dict[int, dict[str, str]]]:
    """Load and verify coherent LBPH model and int-keyed labels mapping."""
    model_path, labels_path = model_paths(root)
    if not model_path.is_file() or not labels_path.is_file():
        raise FileNotFoundError(
            f"Trained model artifacts not found under {model_path.parent}; run train first"
        )

    try:
        raw_labels_doc = json.loads(labels_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Failed to parse {labels_path.name}: {exc}") from exc

    if not isinstance(raw_labels_doc, dict):
        raise ValueError("labels.json must contain a JSON object")

    expected_sha256 = raw_labels_doc.get("model_sha256")
    if isinstance(expected_sha256, str):
        actual_sha256 = hashlib.sha256(model_path.read_bytes()).hexdigest()
        if actual_sha256 != expected_sha256:
            raise ValueError("Model artifact does not match labels.json checksum (stale labels)")
        raw_mapping = raw_labels_doc.get("labels")
    elif "labels" in raw_labels_doc:
        raise ValueError("labels.json is missing a valid model_sha256 checksum")
    else:
        raw_mapping = raw_labels_doc

    if not isinstance(raw_mapping, dict) or not raw_mapping:
        raise ValueError("labels.json contains no label mappings")

    labels: dict[int, dict[str, str]] = {}
    for raw_key, raw_entry in raw_mapping.items():
        try:
            label_id = int(raw_key)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Non-integer label key in labels.json: {raw_key!r}") from exc
        if label_id < 0:
            raise ValueError(f"Negative label key in labels.json: {label_id}")
        if not isinstance(raw_entry, dict):
            raise ValueError(f"Label entry for {label_id} must be an object")
        valid_id = enrollment.validate_person_id(raw_entry.get("person_id"))
        clean_name = enrollment.validate_name(raw_entry.get("name"))
        labels[label_id] = {"person_id": valid_id, "name": clean_name}

    recognizer = _create_lbph_recognizer()
    try:
        recognizer.read(str(model_path))
    except Exception as exc:
        raise ValueError(f"Failed to load LBPH model from {model_path}: {exc}") from exc

    try:
        trained_labels = recognizer.getLabels()
    except Exception as exc:
        raise ValueError(f"Failed to inspect labels from LBPH model: {exc}") from exc

    if trained_labels is None:
        raise ValueError("Loaded LBPH model has no trained labels")
    model_label_set = {int(value) for value in np.asarray(trained_labels).ravel()}
    if not model_label_set or model_label_set != set(labels.keys()):
        raise ValueError("LBPH model labels do not match labels.json (stale or incoherent model)")

    return recognizer, labels

