"""Frame source abstractions for local image files, webcams, and ESP32 HTTP cameras."""

from __future__ import annotations

from abc import ABC, abstractmethod
import http.client
import ipaddress
import math
import os
from pathlib import Path
import socket
import time
from typing import Optional, Tuple, Union
from urllib.parse import urlsplit

import cv2
import numpy as np

DEFAULT_ESP32_TIMEOUT: float = 2.5
DEFAULT_ESP32_MAX_BYTES: int = 2 * 1024 * 1024
ESP32_CAPTURE_PATH = "/capture"
_ESP32_READ_CHUNK_SIZE = 65536
_ALLOWED_ESP32_IPV4_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("127.0.0.0/8"),
)


class CameraSourceError(RuntimeError):
    """Raised when a frame source cannot be opened or read."""


def load_image(path: Union[str, Path]) -> np.ndarray:
    """Decode an image file via pathlib bytes so Unicode Windows paths work."""
    image_path = Path(path)
    if not image_path.is_file():
        raise FileNotFoundError(f"Image file not found: {image_path}")
    try:
        raw_bytes = image_path.read_bytes()
    except OSError as exc:
        raise CameraSourceError(f"Failed to read image file {image_path}: {exc}") from exc
    if not raw_bytes:
        raise CameraSourceError(f"Image file is empty: {image_path}")
    buffer = np.frombuffer(raw_bytes, dtype=np.uint8)
    frame = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        raise CameraSourceError(f"Failed to decode image file: {image_path}")
    return frame


class FrameSource(ABC):
    """Replaceable frame source interface supporting read/close and context use."""

    @abstractmethod
    def read(self) -> Optional[np.ndarray]:
        """Return the next BGR frame, or None when a finite source is exhausted."""

    @abstractmethod
    def close(self) -> None:
        """Release any underlying capture resources promptly."""

    def __enter__(self) -> "FrameSource":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


class ImageSource(FrameSource):
    """Single-shot frame source backed by a local image file."""

    def __init__(self, path: Union[str, Path]) -> None:
        self.path = Path(path)
        self._consumed = False
        self._closed = False

    def read(self) -> Optional[np.ndarray]:
        if self._closed or self._consumed:
            return None
        self._consumed = True
        return load_image(self.path)

    def close(self) -> None:
        self._closed = True
        self._consumed = True


class WebcamSource(FrameSource):
    """Webcam frame source using OpenCV VideoCapture."""

    def __init__(self, index: int = 0) -> None:
        self._capture = None
        self._closed = False
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError(f"Webcam index must be a non-negative integer, got: {index!r}")
        self.index = index

    def _open(self) -> None:
        if self._closed:
            raise CameraSourceError("Cannot read from a closed WebcamSource")
        if self._capture is not None:
            return

        capture = None
        if os.name == "nt" and hasattr(cv2, "CAP_DSHOW"):
            try:
                capture = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
                if not capture.isOpened():
                    capture.release()
                    capture = None
            except TypeError:
                capture = None

        if capture is None:
            capture = cv2.VideoCapture(self.index)

        if capture is None or not capture.isOpened():
            if capture is not None:
                capture.release()
            raise CameraSourceError(f"Failed to open webcam index {self.index}")

        self._capture = capture

    def read(self) -> np.ndarray:
        self._open()
        assert self._capture is not None
        ok, frame = self._capture.read()
        if not ok or frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
            raise CameraSourceError(f"Failed to read frame from webcam index {self.index}")
        return frame

    def close(self) -> None:
        self._closed = True
        capture = getattr(self, "_capture", None)
        self._capture = None
        if capture is not None:
            try:
                capture.release()
            except Exception:
                pass

    def __del__(self) -> None:
        self.close()


def validate_esp32_capture_url(url: str) -> Tuple[str, int, str]:
    """Validate an ESP32-CAM HTTP /capture URL on a private IPv4 or loopback host.

    Returns (connect_host, port, normalized_url).
    """
    if not isinstance(url, str) or not url:
        raise ValueError("ESP32 camera URL must be a non-empty string")
    if url != url.strip() or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        raise ValueError("ESP32 camera URL must not contain whitespace or control characters")
    if "#" in url:
        raise ValueError("ESP32 camera URL must not contain a fragment")
    if "?" in url:
        raise ValueError("ESP32 camera URL must use exact /capture path without query parameters")

    parsed = urlsplit(url)
    if parsed.scheme.lower() != "http":
        raise ValueError(f"ESP32 camera URL must use http:// scheme, got: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("ESP32 camera URL must not contain userinfo")
    if parsed.fragment:
        raise ValueError("ESP32 camera URL must not contain a fragment")
    if parsed.query:
        raise ValueError("ESP32 camera URL must not contain query parameters")
    if parsed.path != ESP32_CAPTURE_PATH:
        raise ValueError(f"ESP32 camera URL path must be exact '{ESP32_CAPTURE_PATH}', got: {parsed.path!r}")
    if not parsed.netloc or parsed.netloc.endswith(":"):
        raise ValueError("ESP32 camera URL must include a valid host and optional non-empty port")

    try:
        raw_port = parsed.port
    except ValueError as exc:
        raise ValueError(f"ESP32 camera URL has an invalid port: {exc}") from exc
    port = 80 if raw_port is None else raw_port
    if not (1 <= port <= 65535):
        raise ValueError(f"ESP32 camera URL port must be between 1 and 65535, got: {port}")

    raw_host = parsed.hostname
    if not raw_host:
        raise ValueError("ESP32 camera URL must include a private IPv4 or loopback host")

    is_bracketed = parsed.netloc.startswith("[")
    try:
        ip = ipaddress.ip_address(raw_host)
    except ValueError:
        if is_bracketed:
            raise ValueError(f"ESP32 camera host {raw_host!r} is not a valid IPv6 loopback address")
        if raw_host.lower() == "localhost":
            connect_host = "127.0.0.1"
            display_host = "localhost"
        else:
            raise ValueError(
                f"ESP32 camera host {raw_host!r} is not an allowed private IPv4 or loopback address"
            )
    else:
        if isinstance(ip, ipaddress.IPv4Address):
            if is_bracketed:
                raise ValueError("ESP32 camera IPv4 host must not be bracketed")
            if not any(ip in network for network in _ALLOWED_ESP32_IPV4_NETWORKS):
                raise ValueError(
                    f"ESP32 camera IPv4 host {ip} must be a private RFC1918 or loopback address"
                )
            connect_host = str(ip)
            display_host = str(ip)
        elif isinstance(ip, ipaddress.IPv6Address):
            if "%" in raw_host or ip != ipaddress.IPv6Address("::1"):
                raise ValueError(
                    f"ESP32 camera IPv6 host {ip} is not allowed; only loopback (::1) is permitted"
                )
            connect_host = str(ip)
            display_host = f"[{ip}]"
        else:
            raise ValueError(f"Unsupported ESP32 camera host: {raw_host!r}")

    if raw_port is None:
        normalized_url = f"http://{display_host}{ESP32_CAPTURE_PATH}"
    else:
        normalized_url = f"http://{display_host}:{port}{ESP32_CAPTURE_PATH}"
    return connect_host, port, normalized_url


class Esp32CameraSource(FrameSource):
    """Single-request HTTP still-frame source for an ESP32-CAM OV3660 /capture endpoint."""

    def __init__(
        self,
        url: str,
        timeout: float = DEFAULT_ESP32_TIMEOUT,
        max_bytes: int = DEFAULT_ESP32_MAX_BYTES,
    ) -> None:
        self._closed = False
        self._active_conn: Optional[http.client.HTTPConnection] = None
        self._active_response: Optional[http.client.HTTPResponse] = None
        self._request_seq = 0

        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError(f"ESP32 camera timeout must be a finite positive number, got: {timeout!r}")
        timeout_val = float(timeout)
        if not math.isfinite(timeout_val) or timeout_val <= 0.0:
            raise ValueError(f"ESP32 camera timeout must be a finite positive number, got: {timeout!r}")

        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError(f"ESP32 camera max_bytes must be a positive integer, got: {max_bytes!r}")

        connect_host, port, normalized_url = validate_esp32_capture_url(url)
        self._connect_host = connect_host
        self._port = port
        self.url = normalized_url
        self.timeout = timeout_val
        self.max_bytes = max_bytes

    def read(self) -> np.ndarray:
        if self._closed:
            raise CameraSourceError("Cannot read from a closed Esp32CameraSource")

        self._request_seq += 1
        target = f"{ESP32_CAPTURE_PATH}?_cb={self._request_seq}-{time.time_ns()}"
        deadline = time.monotonic() + self.timeout
        conn = http.client.HTTPConnection(self._connect_host, self._port, timeout=self.timeout)
        response: Optional[http.client.HTTPResponse] = None
        raw_sock: Optional[socket.socket] = None
        self._active_conn = conn
        try:
            headers = {
                "Cache-Control": "no-cache, no-store, max-age=0",
                "Pragma": "no-cache",
                "Connection": "close",
                "Accept": "image/jpeg",
            }
            conn.request("GET", target, headers=headers)
            raw_sock = conn.sock
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise CameraSourceError(f"Timed out waiting for ESP32 camera response ({self.url})")
            if raw_sock is not None and raw_sock.fileno() != -1:
                raw_sock.settimeout(remaining)

            response = conn.getresponse()
            self._active_response = response
            if 300 <= response.status < 400:
                raise CameraSourceError(
                    f"ESP32 camera redirect rejected (HTTP {response.status})"
                )
            if response.status != 200:
                raise CameraSourceError(
                    f"ESP32 camera returned HTTP {response.status}"
                )

            content_type = response.getheader("Content-Type")
            if content_type is not None:
                media_type = content_type.split(";", 1)[0].strip().lower()
                if media_type not in ("image/jpeg", "image/jpg"):
                    raise CameraSourceError(
                        f"ESP32 camera returned unsupported Content-Type: {content_type!r}"
                    )

            expected_length: Optional[int] = None
            raw_length = response.getheader("Content-Length")
            if raw_length is not None:
                try:
                    expected_length = int(raw_length.strip())
                except ValueError as exc:
                    raise CameraSourceError(
                        f"ESP32 camera returned invalid Content-Length: {raw_length!r}"
                    ) from exc
                if expected_length <= 0:
                    raise CameraSourceError("ESP32 camera returned an empty response")
                if expected_length > self.max_bytes:
                    raise CameraSourceError(
                        f"ESP32 camera response length {expected_length} exceeds limit of {self.max_bytes} bytes"
                    )

            chunks: list[bytes] = []
            total_bytes = 0
            read_chunk = (
                response.read1
                if callable(getattr(response, "read1", None))
                else response.read
            )
            while not response.isclosed():
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    raise CameraSourceError(f"Timed out reading frame from ESP32 camera ({self.url})")
                sock = conn.sock if conn.sock is not None else raw_sock
                if sock is not None and sock.fileno() != -1:
                    sock.settimeout(remaining)
                to_read = min(_ESP32_READ_CHUNK_SIZE, (self.max_bytes + 1) - total_bytes)
                chunk = read_chunk(to_read)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > self.max_bytes:
                    raise CameraSourceError(
                        f"ESP32 camera response exceeded maximum size of {self.max_bytes} bytes"
                    )
                chunks.append(chunk)

            if deadline - time.monotonic() <= 0.0:
                raise CameraSourceError(f"Timed out reading frame from ESP32 camera ({self.url})")

            raw_bytes = b"".join(chunks)
            if expected_length is not None and len(raw_bytes) != expected_length:
                raise CameraSourceError(
                    "ESP32 camera connection closed before full JPEG frame was received"
                )
            if not raw_bytes:
                raise CameraSourceError("ESP32 camera returned an empty response")
            if not raw_bytes.startswith(b"\xff\xd8") or not raw_bytes.endswith(b"\xff\xd9"):
                raise CameraSourceError("ESP32 camera response is not a valid complete JPEG image")

            buffer = np.frombuffer(raw_bytes, dtype=np.uint8)
            frame = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
            if (
                frame is None
                or not isinstance(frame, np.ndarray)
                or frame.size == 0
                or frame.ndim != 3
                or frame.shape[2] != 3
                or frame.shape[0] <= 0
                or frame.shape[1] <= 0
            ):
                raise CameraSourceError("Failed to decode JPEG frame from ESP32 camera")
            return frame
        except CameraSourceError:
            raise
        except (http.client.HTTPException, OSError, TimeoutError, socket.timeout, cv2.error, ValueError) as exc:
            raise CameraSourceError(
                f"Failed to read frame from ESP32 camera ({self.url}): {exc}"
            ) from exc
        finally:
            if self._active_response is response:
                self._active_response = None
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            if self._active_conn is conn:
                self._active_conn = None
            try:
                conn.close()
            except Exception:
                pass

    def close(self) -> None:
        self._closed = True
        response = getattr(self, "_active_response", None)
        self._active_response = None
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        conn = getattr(self, "_active_conn", None)
        self._active_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def __del__(self) -> None:
        self.close()

