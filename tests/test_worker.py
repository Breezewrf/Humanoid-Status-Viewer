import time

from humanoid_status_viewer.camera.models import CameraConfig, CameraDevice
from humanoid_status_viewer.camera.worker import CameraWorker


class FakeEncoded:
    def tobytes(self):
        return b"jpeg-data"


class FakeCapture:
    instances = 0

    def __init__(self, *_args):
        type(self).instances += 1
        self.opened = True
        self.properties = {}

    def isOpened(self):
        return self.opened

    def set(self, key, value):
        self.properties[key] = value
        return True

    def get(self, key):
        return self.properties.get(key, 0)

    def read(self):
        time.sleep(0.002)
        return True, object()

    def release(self):
        self.opened = False


def test_worker_shares_capture_and_emits_mjpeg(monkeypatch):
    from humanoid_status_viewer.camera import worker as worker_module

    FakeCapture.instances = 0
    monkeypatch.setattr(worker_module.cv2, "VideoCapture", FakeCapture)
    monkeypatch.setattr(worker_module.cv2, "imencode", lambda *_args: (True, FakeEncoded()))
    monkeypatch.setattr(worker_module.cv2, "VideoWriter_fourcc", lambda *_args: 0)

    device = CameraDevice("camera", "Camera", "/dev/video0", "/dev/video0")
    worker = CameraWorker(device, CameraConfig(), idle_timeout=0.05)
    first = worker.frames()
    second = worker.frames()
    try:
        assert b"jpeg-data" in next(first)
        assert b"jpeg-data" in next(second)
        assert FakeCapture.instances == 1
        assert worker.status()["subscribers"] == 2
    finally:
        first.close()
        second.close()
        worker.stop()

    assert worker.status()["subscribers"] == 0
