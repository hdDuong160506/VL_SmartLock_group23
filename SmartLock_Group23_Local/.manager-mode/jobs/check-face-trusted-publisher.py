from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path.cwd() / "face-ai/src"))
import main
import mqtt_output

ARGS = ["recognize", "--esp32-camera", "http://127.0.0.1/capture", "--no-preview", "--trusted-mqtt"]
CREDENTIALS = {"SMARTLOCK_FACE_MQTT_USER": "ai-fixture", "SMARTLOCK_FACE_MQTT_PASSWORD": "test-secret"}

class TrustedPublisherTest(unittest.TestCase):
    def rejected(self, args, settings):
        with mock.patch.dict("os.environ", settings, clear=True), \
             mock.patch.object(main.mqtt_output, "MqttPublisher") as publisher, \
             redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            try:
                code = main.main(args)
            except SystemExit as exc:
                code = exc.code
            self.assertNotEqual(code, 0)
            publisher.assert_not_called()

    def test_missing_credentials_and_public_broker_fail_closed(self):
        self.rejected(ARGS + ["--broker", "127.0.0.1"], {})
        self.rejected(ARGS + ["--broker", mqtt_output.DEFAULT_BROKER], CREDENTIALS)

    def test_library_cannot_bypass_trusted_requirements(self):
        with self.assertRaises(ValueError):
            mqtt_output.MqttPublisher(broker=mqtt_output.DEFAULT_BROKER,
                                      topic=mqtt_output.TRUSTED_TOPIC,
                                      username="ai-fixture", password="secret")
        with self.assertRaises(ValueError):
            mqtt_output.MqttPublisher(broker="127.0.0.1",
                                      topic=mqtt_output.TRUSTED_TOPIC)
        with self.assertRaises(ValueError):
            mqtt_output.MqttPublisher(broker="127.0.0.1",
                                      topic=mqtt_output.TRUSTED_TOPIC,
                                      username="ai-fixture")

    def test_captures_publish_on_authenticated_topic(self):
        camera = mock.MagicMock()
        camera.__enter__.return_value = camera
        camera.read.side_effect = [np.zeros((8, 8, 3),np.uint8), KeyboardInterrupt]
        detector = mock.MagicMock()
        detector.detect.return_value = []
        with mock.patch.dict("os.environ", CREDENTIALS, clear=True), \
             mock.patch.object(main.mqtt_output, "MqttPublisher") as publisher_type, \
             mock.patch.object(main.camera_source, "Esp32CameraSource", return_value=camera), \
             mock.patch.object(main.training, "load_model", return_value=(object(),{0:{"person_id":"user01"}})), \
             mock.patch.object(main.training, "model_signature", return_value=(1,2,3,4)), \
             mock.patch.object(main.recognition, "HaarDetector", return_value=detector), \
             mock.patch.object(main.time, "sleep"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            publisher = publisher_type.return_value
            publisher.start.return_value = True
            publisher.is_connected = True
            code = main.main(ARGS + ["--broker", "127.0.0.1"])
        self.assertEqual(code,0)
        options = publisher_type.call_args.kwargs
        self.assertEqual(options["topic"],"smartlock/group23/private/face_event")
        self.assertEqual(options["username"],CREDENTIALS["SMARTLOCK_FACE_MQTT_USER"])
        self.assertEqual(options["password"],CREDENTIALS["SMARTLOCK_FACE_MQTT_PASSWORD"])
        payload = publisher.publish_event.call_args.args[0]
        self.assertEqual(payload["source"],"esp32_camera")
        self.assertEqual(payload["frame_seq"],1)
        self.assertEqual(payload["door_action"],"NONE")

if __name__ == "__main__":
    unittest.main()