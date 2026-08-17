import pytest

from humanoid_status_viewer.camera.manager import CameraManager, CameraNotFoundError
from humanoid_status_viewer.camera.models import CameraDevice, CameraMode


@pytest.fixture
def device():
    return CameraDevice(
        id="camera-one",
        name="Test Camera",
        device="/dev/video-test",
        node="/dev/video-test",
        modes=(
            CameraMode("YUYV", 640, 480, (30.0,)),
            CameraMode("MJPG", 1280, 720, (30.0, 15.0)),
        ),
    )


def test_manager_prefers_mjpg_near_720p(device):
    manager = CameraManager(lambda: [device])

    camera = manager.cameras()[0]

    assert camera["status"]["requested_config"] == {
        "pixel_format": "MJPG",
        "width": 1280,
        "height": 720,
        "fps": 30.0,
        "jpeg_quality": 80,
    }


def test_manager_rejects_unadvertised_format(device):
    manager = CameraManager(lambda: [device])

    with pytest.raises(ValueError, match="not advertised"):
        manager.configure("camera-one", {"pixel_format": "H264"})


def test_manager_reports_missing_camera():
    manager = CameraManager(lambda: [])

    with pytest.raises(CameraNotFoundError):
        manager.status("missing")
