from contextlib import redirect_stdout
from io import StringIO
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
import main as cli


class WebcamPreviewTests(unittest.TestCase):
    def run_enrollment(self, root, extra_args=()):
        return cli.main([
            "enroll", "user01", "--name", "Demo", "--consent", "--webcam", "0",
            "--samples", "1", "--data-root", root, *extra_args,
        ])

    def prepare_camera(self, values, keys):
        camera = mock.Mock()
        camera.__enter__ = mock.Mock(return_value=camera)
        camera.__exit__ = mock.Mock(return_value=False)
        camera.read.side_effect = [np.full((480, 640, 3), value, np.uint8) for value in values]
        detector = mock.Mock()
        detector.detect.side_effect = lambda frame: [frame]
        controls = {
            "namedWindow": mock.Mock(),
            "imshow": mock.Mock(),
            "waitKey": mock.Mock(side_effect=keys),
            "getWindowProperty": mock.Mock(return_value=1),
            "destroyWindow": mock.Mock(),
        }
        for target, patch in controls.items():
            self.enterContext(mock.patch.object(cv2, target, patch))
        self.enterContext(mock.patch.object(cli.camera_source, "WebcamSource", return_value=camera))
        self.enterContext(mock.patch.object(cli.recognition, "HaarDetector", return_value=detector))
        enroll = self.enterContext(mock.patch.object(cli.enrollment, "enroll_frames", return_value=1))
        return camera, controls, enroll

    def test_preview_waits_for_space_and_keeps_capture_unmodified(self):
        camera, controls, enroll = self.prepare_camera([10, 20, 30], [-1, 32, -1])
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.run_enrollment(root), 0)
        self.assertGreaterEqual(controls["imshow"].call_count, 2)
        self.assertGreaterEqual(camera.read.call_count, 2)
        captured, = enroll.call_args.kwargs["frames"]
        self.assertIn(int(captured[0, 0, 0]), (20, 30))
        self.assertTrue(np.all(captured == captured[0, 0, 0]))
        camera.__exit__.assert_called_once()
        controls["destroyWindow"].assert_called_once()

    def test_escape_cancels_before_persistence_and_releases_camera(self):
        camera, controls, enroll = self.prepare_camera([10], [27])
        with tempfile.TemporaryDirectory() as root:
            self.assertNotEqual(self.run_enrollment(root), 0)
        enroll.assert_not_called()
        camera.__exit__.assert_called_once()
        controls["destroyWindow"].assert_called_once()

    def test_no_preview_keeps_noninteractive_capture(self):
        camera, controls, enroll = self.prepare_camera([10], [])
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.run_enrollment(root, ["--no-preview"]), 0)
        controls["imshow"].assert_not_called()
        controls["waitKey"].assert_not_called()
        camera.__exit__.assert_called_once()
        enroll.assert_called_once()

    def test_recognition_preview_updates_every_frame_and_keeps_mqtt_deduplicated(self):
        with tempfile.TemporaryDirectory() as root:
            raw, camera, controls, output = self.prepare_recognition([None, 27])
            cli_args = ["recognize", "--webcam", "0", "--data-root", root, "--mqtt",
                        "--broker", "127.0.0.1", "--dedup-seconds", "100"]
            publisher_class = self.enterContext(mock.patch.object(cli.mqtt_output, "MqttPublisher"))
            publisher = publisher_class.return_value
            publisher.start.return_value = True
            publisher.is_connected = True
            self.assertEqual(cli.main(cli_args), 0)
        self.assertEqual(controls["imshow"].call_count, 2)
        for call in controls["imshow"].call_args_list:
            shown = call.args[1]
            self.assertFalse(np.array_equal(shown, raw))
            self.assertFalse(np.shares_memory(shown, raw))
        self.assertTrue(np.all(raw == 35))
        self.assertIn('"result":"RECOGNIZED"', output.getvalue())
        self.assertEqual(len(output.getvalue().strip().splitlines()), 1)
        publisher.publish_event.assert_called_once()
        publisher.close.assert_called_once()
        self.assertTrue(publisher.close.call_args.kwargs["send_offline"])
        controls["destroyWindow"].assert_called_once()
        camera.__exit__.assert_called_once()

    def test_recognition_no_preview_preserves_terminal_only_session(self):
        with tempfile.TemporaryDirectory() as root:
            _, camera, controls, output = self.prepare_recognition([])
            frame = camera.read.return_value
            camera.read.side_effect = [frame, KeyboardInterrupt]
            self.assertEqual(cli.main(["recognize", "--webcam", "0", "--no-preview",
                                       "--data-root", root]), 0)
        controls["imshow"].assert_not_called()
        controls["waitKey"].assert_not_called()
        self.assertIn('"result":"RECOGNIZED"', output.getvalue())
        camera.__exit__.assert_called_once()

    def prepare_recognition(self, keys):
        raw = np.full((480, 640, 3), 35, np.uint8)
        camera = mock.MagicMock()
        camera.__enter__.return_value = camera
        camera.read.return_value = raw
        controls = {
            "namedWindow": mock.Mock(),
            "imshow": mock.Mock(),
            "waitKey": mock.Mock(side_effect=[-1 if key is None else key for key in keys]),
            "getWindowProperty": mock.Mock(return_value=1),
            "destroyWindow": mock.Mock(),
        }
        for target, patch in controls.items():
            self.enterContext(mock.patch.object(cv2, target, patch))
        self.enterContext(mock.patch.object(cli.camera_source, "WebcamSource", return_value=camera))
        self.enterContext(mock.patch.object(cli.training, "load_model", return_value=(mock.Mock(), {})))
        self.enterContext(mock.patch.object(cli.training, "model_signature", return_value="test-model"))
        self.enterContext(mock.patch.object(cli.recognition, "HaarDetector"))
        event = {
            "type": "face_event", "source": "webcam", "result": "RECOGNIZED",
            "person_id": "user01", "distance": 30.0, "threshold": 65.0,
            "face_count": 1, "timestamp": "2026-12-09T04:00:00Z", "door_action": "NONE",
        }
        self.enterContext(mock.patch.object(cli.recognition, "evaluate", return_value=event))
        output = self.enterContext(redirect_stdout(StringIO()))
        return raw, camera, controls, output

