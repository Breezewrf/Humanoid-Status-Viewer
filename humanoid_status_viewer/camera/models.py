from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class CameraMode:
    pixel_format: str
    width: int
    height: int
    fps: tuple[float, ...] = ()
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["fps"] = list(self.fps)
        return data


@dataclass(frozen=True)
class CameraDevice:
    id: str
    name: str
    device: str
    node: str
    stable_path: str | None = None
    driver: str = ""
    bus_info: str = ""
    modes: tuple[CameraMode, ...] = ()
    capability_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "device": self.device,
            "node": self.node,
            "stable_path": self.stable_path,
            "driver": self.driver,
            "bus_info": self.bus_info,
            "modes": [mode.to_dict() for mode in self.modes],
            "capability_error": self.capability_error,
        }


@dataclass(frozen=True)
class CameraConfig:
    pixel_format: str = "MJPG"
    width: int = 1280
    height: int = 720
    fps: float = 30.0
    jpeg_quality: int = 80

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], current: CameraConfig | None = None
    ) -> CameraConfig:
        base = current or cls()
        pixel_format = str(data.get("pixel_format", base.pixel_format)).upper()
        if not 1 <= len(pixel_format) <= 4 or not pixel_format.isascii():
            raise ValueError("pixel_format must be a 1-4 character ASCII FOURCC")
        width = int(data.get("width", base.width))
        height = int(data.get("height", base.height))
        fps = float(data.get("fps", base.fps))
        jpeg_quality = int(data.get("jpeg_quality", base.jpeg_quality))
        if not 1 <= width <= 16384 or not 1 <= height <= 16384:
            raise ValueError("width and height must be between 1 and 16384")
        if not 0.1 <= fps <= 1000:
            raise ValueError("fps must be between 0.1 and 1000")
        if not 20 <= jpeg_quality <= 100:
            raise ValueError("jpeg_quality must be between 20 and 100")
        return cls(pixel_format, width, height, fps, jpeg_quality)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraStatus:
    state: str = "idle"
    subscribers: int = 0
    frame_sequence: int = 0
    measured_fps: float = 0.0
    last_frame_at: float | None = None
    last_error: str | None = None
    consecutive_errors: int = 0
    requested_config: CameraConfig = field(default_factory=CameraConfig)
    actual_config: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "subscribers": self.subscribers,
            "frame_sequence": self.frame_sequence,
            "measured_fps": round(self.measured_fps, 1),
            "last_frame_at": self.last_frame_at,
            "last_error": self.last_error,
            "consecutive_errors": self.consecutive_errors,
            "requested_config": self.requested_config.to_dict(),
            "actual_config": self.actual_config,
        }
