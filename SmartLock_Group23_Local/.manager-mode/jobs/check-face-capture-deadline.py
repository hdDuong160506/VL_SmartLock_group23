from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from threading import Thread
import time
import unittest
import cv2
import numpy as np

sys.path.insert(0, str(Path.cwd() / "face-ai/src"))
from camera_source import CameraSourceError, Esp32CameraSource

class CameraDeadlineTest(unittest.TestCase):
    def test_absolute_budget_with_connection_close(self):
        ok, encoded = cv2.imencode(".jpg", np.full((35, 50, 3), 95, dtype=np.uint8))
        self.assertTrue(ok)
        jpeg = encoded.tobytes()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpeg)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    time.sleep(0.20)
                    self.wfile.write(jpeg[:32])
                    self.wfile.flush()
                    time.sleep(0.32)
                    self.wfile.write(jpeg[32:])
                except OSError:
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with Esp32CameraSource(f"http://127.0.0.1:{server.server_port}/capture", timeout=0.38) as source:
                with self.assertRaises(CameraSourceError):
                    source.read()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

if __name__ == "__main__":
    unittest.main()