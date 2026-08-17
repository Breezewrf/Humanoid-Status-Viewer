from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import replace
from typing import Iterator

import cv2

from .models import CameraConfig, CameraDevice, CameraStatus


def _decode_fourcc(value: float) -> str:
    integer = int(value)
    return "".join(chr((integer >> (8 * index)) & 0xFF) for index in range(4)).rstrip("\0")


class CameraWorker:
    """Owns one VideoCapture and publishes only its newest encoded frame."""

    def __init__(
        self,
        device: CameraDevice,
        config: CameraConfig,
        *,
        idle_timeout: float = 10.0,
    ) -> None:
        self._device = device
        self._config = config
        self._status = CameraStatus(requested_config=config)
        self._idle_timeout = idle_timeout
        self._condition = threading.Condition(threading.RLock())
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._reopen_event = threading.Event()
        self._jpeg: bytes | None = None
        self._last_subscriber_at = time.monotonic()
        self._config_revision = 0
        self._applied_revision = -1

    @property
    def device(self) -> CameraDevice:
        with self._condition:
            return self._device

    def update_device(self, device: CameraDevice) -> None:
        with self._condition:
            path_changed = device.device != self._device.device
            self._device = device
            if path_changed:
                self._reopen_event.set()

    def status(self) -> dict:
        with self._condition:
            snapshot = replace(self._status)
        return snapshot.to_dict()

    def configure(self, config: CameraConfig, wait_timeout: float = 3.0) -> dict:
        with self._condition:
            self._config = config
            self._status.requested_config = config
            self._config_revision += 1
            revision = self._config_revision
            running = self._thread is not None and self._thread.is_alive()
            if running:
                self._reopen_event.set()
                self._condition.wait_for(
                    lambda: self._applied_revision >= revision or self._stop_event.is_set(),
                    timeout=wait_timeout,
                )
            return self.status()

    def subscribe(self) -> None:
        with self._condition:
            self._status.subscribers += 1
            self._last_subscriber_at = time.monotonic()
            self._ensure_started_locked()

    def unsubscribe(self) -> None:
        with self._condition:
            self._status.subscribers = max(0, self._status.subscribers - 1)
            self._last_subscriber_at = time.monotonic()
            self._condition.notify_all()

    def frames(self) -> Iterator[bytes]:
        self.subscribe()
        sequence = -1
        try:
            while True:
                with self._condition:
                    available = self._condition.wait_for(
                        lambda: (
                            self._status.frame_sequence > sequence and self._jpeg is not None
                        )
                        or self._stop_event.is_set(),
                        timeout=5.0,
                    )
                    if self._stop_event.is_set():
                        return
                    if not available or self._jpeg is None:
                        continue
                    sequence = self._status.frame_sequence
                    jpeg = self._jpeg
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(jpeg)).encode("ascii") + b"\r\n\r\n"
                    + jpeg
                    + b"\r\n"
                )
        finally:
            self.unsubscribe()

    def stop(self) -> None:
        with self._condition:
            self._stop_event.set()
            self._condition.notify_all()
            thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        with self._condition:
            self._thread = None
            self._status.state = "stopped"

    def _ensure_started_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"camera-{self._device.id}",
            daemon=True,
        )
        self._thread.start()

    def _open_capture(self):
        with self._condition:
            device_path = self._device.device
            config = self._config
            revision = self._config_revision
            self._status.state = "connecting"
            self._status.last_error = None

        capture = cv2.VideoCapture(device_path, cv2.CAP_V4L2)
        if not capture.isOpened():
            capture.release()
            raise RuntimeError(f"could not open {device_path}")

        fourcc = cv2.VideoWriter_fourcc(*config.pixel_format.ljust(4)[:4])
        capture.set(cv2.CAP_PROP_FOURCC, fourcc)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, config.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, config.height)
        capture.set(cv2.CAP_PROP_FPS, config.fps)
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        actual = {
            "pixel_format": _decode_fourcc(capture.get(cv2.CAP_PROP_FOURCC)),
            "width": int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "fps": round(float(capture.get(cv2.CAP_PROP_FPS)), 3),
        }
        with self._condition:
            self._status.actual_config = actual
            self._status.state = "streaming"
            self._status.last_error = None
            self._status.consecutive_errors = 0
            self._applied_revision = revision
            self._condition.notify_all()
        return capture

    def _set_error(self, message: str, *, reconnecting: bool = True) -> int:
        with self._condition:
            self._status.last_error = message
            self._status.consecutive_errors += 1
            self._status.state = "reconnecting" if reconnecting else "error"
            self._condition.notify_all()
            return self._status.consecutive_errors

    def _idle_expired(self) -> bool:
        with self._condition:
            return (
                self._status.subscribers == 0
                and time.monotonic() - self._last_subscriber_at >= self._idle_timeout
            )

    def _run(self) -> None:
        capture = None
        frame_times: deque[float] = deque(maxlen=31)
        backoff = 0.25
        try:
            while not self._stop_event.is_set():
                if self._idle_expired():
                    break
                if capture is None or self._reopen_event.is_set():
                    self._reopen_event.clear()
                    if capture is not None:
                        capture.release()
                        capture = None
                    try:
                        capture = self._open_capture()
                        backoff = 0.25
                        frame_times.clear()
                    except Exception as error:
                        self._set_error(str(error))
                        if self._stop_event.wait(backoff):
                            break
                        backoff = min(backoff * 2, 5.0)
                        continue

                ok, frame = capture.read()
                if not ok or frame is None:
                    errors = self._set_error("camera returned an empty frame")
                    if errors >= 3:
                        capture.release()
                        capture = None
                        if self._stop_event.wait(0.25):
                            break
                    continue

                with self._condition:
                    quality = self._config.jpeg_quality
                encoded, jpeg = cv2.imencode(
                    ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality]
                )
                if not encoded:
                    self._set_error("JPEG encoding failed", reconnecting=False)
                    continue

                now = time.time()
                frame_times.append(time.monotonic())
                measured_fps = 0.0
                if len(frame_times) > 1:
                    elapsed = frame_times[-1] - frame_times[0]
                    if elapsed > 0:
                        measured_fps = (len(frame_times) - 1) / elapsed
                with self._condition:
                    self._jpeg = jpeg.tobytes()
                    self._status.frame_sequence += 1
                    self._status.last_frame_at = now
                    self._status.measured_fps = measured_fps
                    self._status.consecutive_errors = 0
                    self._status.last_error = None
                    self._status.state = "streaming"
                    self._condition.notify_all()
        finally:
            if capture is not None:
                capture.release()
            with self._condition:
                self._thread = None
                if not self._stop_event.is_set():
                    self._status.state = "idle"
                self._condition.notify_all()
