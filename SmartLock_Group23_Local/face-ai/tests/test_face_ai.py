import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

BASE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))

from enrollment import delete_person, enroll_frames, list_people
from mqtt_output import public_event
from recognition import HaarDetector, evaluate
from training import load_model, train_model


class Crops:
    def __init__(self, count=1):
        self.count = count

    def detect(self, frame):
        return [frame] * self.count


class DistantModel:
    def predict(self, crop):
        return 0, 100.0


class W12Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.blank = np.zeros((128, 128), dtype=np.uint8)
        self.sample = np.random.default_rng(12).integers(0, 256, (128, 128), dtype=np.uint8)

    def test_actual_haar_blank(self):
        self.assertEqual(HaarDetector().detect(self.blank), [])

    def test_consent_and_invalid_inputs(self):
        with self.assertRaises(ValueError):
            enroll_frames(self.root, "user01", "Demo", [self.sample], Crops(), consent=False)
        with self.assertRaises(ValueError):
            enroll_frames(self.root, "../escape", "Demo", [self.sample], Crops(), consent=True)
        self.assertEqual(enroll_frames(self.root, "user01", "Demo", [self.sample], Crops(0), consent=True), 0)
        self.assertEqual(enroll_frames(self.root, "user01", "Demo", [self.sample], Crops(2), consent=True), 0)
        self.assertEqual(list_people(self.root), [])

    def test_training_without_enough_data(self):
        with self.assertRaises(ValueError):
            train_model(self.root)
        enroll_frames(self.root, "user01", "Demo", [self.sample], Crops(), consent=True)
        with self.assertRaises(ValueError):
            train_model(self.root)

    def test_enroll_train_recognize_delete(self):
        samples = [self.sample, np.roll(self.sample, 1, axis=0), np.roll(self.sample, 2, axis=0)]
        self.assertEqual(enroll_frames(self.root, "user01", "Demo", samples, Crops(), consent=True), 3)
        self.assertEqual(list_people(self.root)[0]["person_id"], "user01")
        train_model(self.root)
        model, labels = load_model(self.root)
        event = evaluate(self.sample, Crops(), model, labels, 65, "image")
        self.assertEqual(event["result"], "RECOGNIZED")
        self.assertEqual(event["person_id"], "user01")
        self.assertLessEqual(event["distance"], event["threshold"])
        self.assertTrue(delete_person(self.root, "user01"))
        self.assertEqual(list_people(self.root), [])
        with self.assertRaises((ValueError, FileNotFoundError)):
            load_model(self.root)

    def test_non_match_and_multiple_faces(self):
        labels = {0: {"person_id": "user01", "name": "Demo"}}
        cases = [(0, "NO_FACE"), (2, "MULTIPLE_FACES"), (1, "UNKNOWN")]
        for count, status in cases:
            with self.subTest(status=status):
                evt = evaluate(self.sample, Crops(count), DistantModel(), labels, 65, "image")
                self.assertEqual(evt["result"], status)
                self.assertEqual(evt["face_count"], count)
                self.assertIsNone(evt["person_id"])
                self.assertEqual(evt["door_action"], "NONE")
                self.assertTrue(evt["timestamp"])

    def test_recognized_distance_is_not_rounded_past_threshold(self):
        model = mock.Mock()
        model.predict.return_value = (0, 65.00006)
        labels = {0: {"person_id": "user01", "name": "Demo"}}
        event = public_event(evaluate(self.sample, Crops(), model, labels, 65.00007, "image"))
        self.assertEqual(event["result"], "RECOGNIZED")
        self.assertEqual(event["distance"], 65.00006)
        self.assertLessEqual(event["distance"], event["threshold"])

    def test_cli_invalid_webcam_index_reports_error_without_traceback(self):
        samples = [self.sample, np.roll(self.sample, 1, axis=0), np.roll(self.sample, 2, axis=0)]
        enroll_frames(self.root, "user01", "Demo", samples, Crops(), consent=True)
        train_model(self.root)
        command = [sys.executable, "-B", str(BASE / "src/main.py"),
                   "recognize", "--data-root", str(self.root), "--webcam", "-1"]
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(json.loads(completed.stdout)["result"], "ERROR")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertNotIn("Exception ignored", completed.stderr)


    def test_public_event_removes_private_data(self):
        evt = evaluate(self.sample, Crops(0), None, {}, 65, "image")
        evt.update({"name": "local display name", "image": "pixels", "embedding": [0.5],
                    "detail": "C:/private path", "door_action": "UNLOCK"})
        public = public_event(evt)
        self.assertEqual(set(public), {"type", "source", "result", "person_id", "distance",
                         "threshold", "face_count", "timestamp", "door_action"})
        self.assertEqual(public["type"], "face_event")
        self.assertEqual(public["door_action"], "NONE")
        self.assertIsNone(public["person_id"])

    def test_cli_sample_event_and_error_without_camera(self):
        command = [sys.executable, "-B", str(BASE / "src/main.py"), "--data-root", str(self.root)]
        completed = subprocess.run(command + ["mqtt-test", "--dry-run"], capture_output=True, text=True,
                                   encoding="utf-8", timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        event = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(event["type"], "face_event")
        self.assertEqual(event["door_action"], "NONE")
        missing = subprocess.run(command + ["recognize", "--image", str(self.root / "absent.jpg")],
                                 capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertNotEqual(missing.returncode, 0)
        self.assertEqual(json.loads(missing.stdout.strip().splitlines()[-1])["result"], "ERROR")
        self.assertNotIn("Traceback", missing.stderr)


if __name__ == "__main__":
    unittest.main()
