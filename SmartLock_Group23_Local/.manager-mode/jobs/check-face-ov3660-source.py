from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
import sys
from threading import Thread
import unittest
from unittest import mock

import cv2
import numpy as np

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "face-ai/src"))
import camera_source
import main
import recognition

class CaptureHTTPTests(unittest.TestCase):
    def test_live_http_frames_and_recovery(self):
        frame = np.full((35, 50, 3), 95, dtype=np.uint8)
        ok, encoded = cv2.imencode(".jpg", frame)
        self.assertTrue(ok)
        paths = []
        responses = iter([(200, encoded.tobytes()), (503, b""), (200, b"bad jpeg"), (200, encoded.tobytes())])
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                paths.append(self.path)
                status, data = next(responses)
                self.send_response(status)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with camera_source.Esp32CameraSource(f"http://127.0.0.1:{server.server_port}/capture", timeout=1.0) as cam:
                self.assertEqual(cam.read().shape, frame.shape)
                with self.assertRaises(camera_source.CameraSourceError):
                    cam.read()
                with self.assertRaises(camera_source.CameraSourceError):
                    cam.read()
                self.assertEqual(cam.read().shape, frame.shape)
            self.assertEqual(len(set(paths)), 4, "frame requests should have distinct cache keys")
            self.assertTrue(all(url.startswith("/capture?") for url in paths))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_reject_non_camera_addresses(self):
        for url in ("https://example.com/capture", "http://127.0.0.1/stream", "http://name@127.0.0.1/capture"):
            with self.subTest(url=url), self.assertRaises((ValueError, camera_source.CameraSourceError)):
                with camera_source.Esp32CameraSource(url, timeout=1.0) as camera:
                    camera.read()

    def test_cli_emits_per_attempt_camera_metadata_and_recovers(self):
        camera = mock.MagicMock()
        camera.__enter__.return_value = camera
        frame = np.zeros((12, 12, 3), dtype=np.uint8)
        camera.read.side_effect = [frame, frame, camera_source.CameraSourceError("read timed out"), frame, KeyboardInterrupt]
        detector = mock.MagicMock()
        detector.detect.return_value = []
        with mock.patch.object(main.camera_source, "Esp32CameraSource", return_value=camera), \
             mock.patch.object(main.training, "load_model", return_value=(object(), {0: {"person_id": "test"}})), \
             mock.patch.object(main.training, "model_signature", return_value=(1, 2, 3, 4)), \
             mock.patch.object(main.recognition, "HaarDetector", return_value=detector), \
             mock.patch.object(main.time, "sleep"), redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            status = main.main(["recognize", "--esp32-camera", "http://127.0.0.1/capture", "--no-preview"])
        self.assertEqual(status, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([e["result"] for e in events], ["NO_FACE", "NO_FACE", "ERROR", "NO_FACE"])
        self.assertEqual([e["frame_seq"] for e in events], [1, 2, 3, 4])
        for event in events:
            self.assertEqual(event["source"], "esp32_camera")
            self.assertEqual(event["camera_id"], "ov3660")
            self.assertRegex(event["session_id"], r"^[0-9a-f]{32}$")
            self.assertEqual(event["session_id"], events[0]["session_id"])
            self.assertEqual(event["door_action"], "NONE")

if __name__ == "__main__":
    unittest.main()