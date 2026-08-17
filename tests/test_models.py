import pytest

from humanoid_status_viewer.camera.models import CameraConfig


def test_camera_config_merges_and_validates_values():
    current = CameraConfig(width=640, height=480, jpeg_quality=70)
    config = CameraConfig.from_dict({"width": 1280, "fps": 15}, current)

    assert config.width == 1280
    assert config.height == 480
    assert config.fps == 15
    assert config.jpeg_quality == 70


@pytest.mark.parametrize(
    "data",
    [
        {"pixel_format": "TOO-LONG"},
        {"width": 0},
        {"height": 20000},
        {"fps": 0},
        {"jpeg_quality": 10},
    ],
)
def test_camera_config_rejects_invalid_values(data):
    with pytest.raises(ValueError):
        CameraConfig.from_dict(data)
