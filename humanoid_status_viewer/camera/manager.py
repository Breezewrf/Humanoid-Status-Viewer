from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .discovery import discover_cameras
from .models import CameraConfig, CameraDevice
from .worker import CameraWorker


class CameraNotFoundError(KeyError):
    pass


class CameraManager:
    def __init__(
        self,
        discovery: Callable[[], list[CameraDevice]] = discover_cameras,
        *,
        refresh_interval: float = 3.0,
    ) -> None:
        self._discovery = discovery
        self._refresh_interval = refresh_interval
        self._last_refresh = 0.0
        self._devices: dict[str, CameraDevice] = {}
        self._workers: dict[str, CameraWorker] = {}
        self._lock = threading.RLock()
        self.refresh(force=True)

    def refresh(self, *, force: bool = False) -> list[CameraDevice]:
        with self._lock:
            if not force and time.monotonic() - self._last_refresh < self._refresh_interval:
                return list(self._devices.values())

        discovered = self._discovery()
        stale_workers: list[CameraWorker] = []
        with self._lock:
            next_devices = {device.id: device for device in discovered}
            for camera_id, worker in self._workers.items():
                if camera_id in next_devices:
                    worker.update_device(next_devices[camera_id])
                else:
                    stale_workers.append(worker)
            for camera_id in set(self._workers) - set(next_devices):
                del self._workers[camera_id]
            self._devices = next_devices
            self._last_refresh = time.monotonic()

        for worker in stale_workers:
            worker.stop()
        return discovered

    def cameras(self) -> list[dict]:
        devices = self.refresh()
        with self._lock:
            workers = dict(self._workers)
        result = []
        for device in devices:
            data = device.to_dict()
            worker = workers.get(device.id)
            data["status"] = worker.status() if worker else self._idle_status(device)
            result.append(data)
        return result

    def get_worker(self, camera_id: str) -> CameraWorker:
        self.refresh()
        with self._lock:
            device = self._devices.get(camera_id)
            if device is None:
                raise CameraNotFoundError(camera_id)
            worker = self._workers.get(camera_id)
            if worker is None:
                worker = CameraWorker(device, self._default_config(device))
                self._workers[camera_id] = worker
            return worker

    def configure(self, camera_id: str, data: dict) -> dict:
        worker = self.get_worker(camera_id)
        current = CameraConfig(**worker.status()["requested_config"])
        config = CameraConfig.from_dict(data, current)
        formats = {mode.pixel_format for mode in worker.device.modes}
        if formats and config.pixel_format not in formats:
            raise ValueError(
                f"pixel format {config.pixel_format!r} is not advertised by this camera"
            )
        return worker.configure(config)

    def status(self, camera_id: str) -> dict:
        return self.get_worker(camera_id).status()

    def shutdown(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            worker.stop()

    @staticmethod
    def _default_config(device: CameraDevice) -> CameraConfig:
        if not device.modes:
            return CameraConfig()
        mode = min(
            device.modes,
            key=lambda item: (
                item.pixel_format != "MJPG",
                abs(item.width * item.height - 1280 * 720),
            ),
        )
        return CameraConfig(
            pixel_format=mode.pixel_format,
            width=mode.width,
            height=mode.height,
            fps=mode.fps[0] if mode.fps else 30.0,
        )

    @classmethod
    def _idle_status(cls, device: CameraDevice) -> dict:
        return {
            "state": "idle",
            "subscribers": 0,
            "frame_sequence": 0,
            "measured_fps": 0.0,
            "last_frame_at": None,
            "last_error": None,
            "consecutive_errors": 0,
            "requested_config": cls._default_config(device).to_dict(),
            "actual_config": None,
        }
