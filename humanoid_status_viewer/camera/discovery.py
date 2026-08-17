from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .models import CameraDevice, CameraMode
from .v4l2 import query_capabilities

FALLBACK_MODES = (
    CameraMode("MJPG", 640, 480, (30.0,)),
    CameraMode("MJPG", 1280, 720, (30.0,)),
    CameraMode("YUYV", 640, 480, (30.0,)),
)


def _stable_paths() -> dict[Path, Path]:
    result: dict[Path, Path] = {}
    for directory in (Path("/dev/v4l/by-id"), Path("/dev/v4l/by-path")):
        if not directory.exists():
            continue
        for link in sorted(directory.iterdir()):
            try:
                node = link.resolve(strict=True)
            except OSError:
                continue
            result.setdefault(node, link)
    return result


def _device_id(stable_key: str) -> str:
    label = re.sub(r"[^a-zA-Z0-9]+", "-", Path(stable_key).name).strip("-").lower()
    digest = hashlib.sha256(stable_key.encode()).hexdigest()[:8]
    return f"{label[:48] or 'camera'}-{digest}"


def discover_cameras(dev_root: Path = Path("/dev")) -> list[CameraDevice]:
    stable_paths = _stable_paths() if dev_root == Path("/dev") else {}
    devices: list[CameraDevice] = []
    for node in sorted(dev_root.glob("video*")):
        stable_path = stable_paths.get(node.resolve())
        open_path = str(stable_path or node)
        stable_key = str(stable_path or node)
        try:
            caps = query_capabilities(str(node))
        except ValueError:
            # This is normally a metadata or output-only V4L2 node.
            continue
        except OSError as error:
            name_path = Path("/sys/class/video4linux") / node.name / "name"
            try:
                name = name_path.read_text().strip()
            except OSError:
                name = node.name
            devices.append(
                CameraDevice(
                    id=_device_id(stable_key),
                    name=name,
                    device=open_path,
                    node=str(node),
                    stable_path=str(stable_path) if stable_path else None,
                    modes=FALLBACK_MODES,
                    capability_error=str(error),
                )
            )
            continue

        devices.append(
            CameraDevice(
                id=_device_id(stable_key),
                name=caps.card or node.name,
                device=open_path,
                node=str(node),
                stable_path=str(stable_path) if stable_path else None,
                driver=caps.driver,
                bus_info=caps.bus_info,
                modes=caps.modes or FALLBACK_MODES,
            )
        )
    return devices
