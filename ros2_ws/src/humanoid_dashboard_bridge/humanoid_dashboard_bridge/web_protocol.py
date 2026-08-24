"""Pure helpers for the restricted dashboard WebSocket protocol.

This module deliberately has no ROS imports so its validation, queueing and
encoding rules can be tested on development machines without ROS installed.
"""
from __future__ import annotations

import math
import posixpath
import re
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Sequence

import msgpack


PROTOCOL_VERSION = 1
ALLOWED_COMMANDS = frozenset({"goal_preview", "confirm", "clear_preview", "cancel"})
ASSET_SUFFIXES = frozenset({".dae", ".stl", ".obj", ".mtl", ".png", ".jpg", ".jpeg", ".webp"})
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,96}$")


class ProtocolError(ValueError):
    pass


def stamp_dict(stamp: Any) -> dict[str, int]:
    return {"sec": int(stamp.sec), "nanosec": int(stamp.nanosec)}


def envelope(message_type: str, sequence: int, stamp: dict[str, int] | None,
             frame_id: str, payload: Any) -> dict[str, Any]:
    return {
        "v": PROTOCOL_VERSION,
        "type": message_type,
        "seq": int(sequence),
        "stamp": stamp or {"sec": 0, "nanosec": 0},
        "frame_id": frame_id,
        "payload": payload,
    }


def pack_envelope(message_type: str, sequence: int, stamp: dict[str, int] | None,
                  frame_id: str, payload: Any) -> bytes:
    return msgpack.packb(envelope(message_type, sequence, stamp, frame_id, payload),
                         use_bin_type=True)


def unpack_command(data: bytes) -> dict[str, Any]:
    try:
        value = msgpack.unpackb(data, raw=False, strict_map_key=False)
    except (ValueError, msgpack.ExtraData, msgpack.FormatError, msgpack.StackError) as exc:
        raise ProtocolError("invalid MessagePack frame") from exc
    if not isinstance(value, dict):
        raise ProtocolError("command frame must be an object")
    if value.get("v") != PROTOCOL_VERSION:
        raise ProtocolError("unsupported protocol version")
    if value.get("type") != "command":
        raise ProtocolError("only command frames are accepted")
    request_id = value.get("request_id")
    command = value.get("command")
    payload = value.get("payload", {})
    if not isinstance(request_id, str) or not REQUEST_ID_RE.fullmatch(request_id):
        raise ProtocolError("invalid request_id")
    if command not in ALLOWED_COMMANDS:
        raise ProtocolError("command is not allowed")
    if not isinstance(payload, dict):
        raise ProtocolError("payload must be an object")
    if command == "goal_preview":
        required = ("frame_id", "x", "y", "yaw")
        if any(key not in payload for key in required):
            raise ProtocolError("goal_preview requires frame_id, x, y and yaw")
        if payload["frame_id"] != "map":
            raise ProtocolError("goal_preview frame_id must be map")
        if not all(isinstance(payload[key], (int, float)) and math.isfinite(payload[key])
                   for key in ("x", "y", "yaw")):
            raise ProtocolError("goal_preview coordinates must be finite numbers")
        if set(payload) - set(required):
            raise ProtocolError("goal_preview contains unknown fields")
    elif payload:
        raise ProtocolError(f"{command} does not accept a payload")
    return {"request_id": request_id, "command": command, "payload": payload}


def encode_occupancy(data: Sequence[int]) -> bytes:
    """Encode ROS signed int8 occupancy losslessly as compact bytes."""
    return bytes(int(value) & 0xFF for value in data)


def encode_grid(message: Any) -> dict[str, Any]:
    info = message.info
    origin = info.origin
    return {
        "width": int(info.width),
        "height": int(info.height),
        "resolution": float(info.resolution),
        "origin": {
            "position": [origin.position.x, origin.position.y, origin.position.z],
            "orientation": [origin.orientation.x, origin.orientation.y,
                            origin.orientation.z, origin.orientation.w],
        },
        "encoding": "signed_i8",
        "data": encode_occupancy(message.data),
    }


def voxel_downsample(points: Iterable[Sequence[float]], voxel_size: float = 0.1,
                     max_points: int = 100_000) -> list[Sequence[float]]:
    if voxel_size <= 0 or max_points <= 0:
        raise ValueError("voxel_size and max_points must be positive")
    selected: dict[tuple[int, int, int], Sequence[float]] = {}
    inverse = 1.0 / voxel_size
    for point in points:
        if len(point) < 3 or not all(math.isfinite(float(v)) for v in point[:3]):
            continue
        key = tuple(math.floor(float(value) * inverse) for value in point[:3])
        if key not in selected:
            selected[key] = point
            if len(selected) >= max_points:
                break
    return list(selected.values())


class LatestWinsBuffer:
    """A bounded per-client buffer that replaces older data of the same type."""

    def __init__(self, capacity: int = 32) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._items: OrderedDict[str, bytes] = OrderedDict()

    def put(self, key: str, data: bytes) -> None:
        self._items.pop(key, None)
        self._items[key] = data
        while len(self._items) > self.capacity:
            self._items.popitem(last=False)

    def pop(self) -> bytes | None:
        if not self._items:
            return None
        _, value = self._items.popitem(last=False)
        return value

    def __len__(self) -> int:
        return len(self._items)


@dataclass(frozen=True)
class AssetPolicy:
    package_roots: dict[str, Path]
    allowed_packages: frozenset[str]
    suffixes: frozenset[str] = ASSET_SUFFIXES

    def resolve(self, package: str, asset_path: str) -> Path:
        if package not in self.allowed_packages or package not in self.package_roots:
            raise ProtocolError("asset package is not allowed")
        if not asset_path or "\\" in asset_path:
            raise ProtocolError("invalid asset path")
        pure = PurePosixPath(asset_path)
        normalized = posixpath.normpath(asset_path)
        if pure.is_absolute() or normalized.startswith("../") or normalized == "..":
            raise ProtocolError("asset path traversal is not allowed")
        if pure.suffix.lower() not in self.suffixes:
            raise ProtocolError("asset file type is not allowed")
        root = self.package_roots[package].resolve()
        target = (root / normalized).resolve()
        if target != root and root not in target.parents:
            raise ProtocolError("asset escaped its package root")
        return target
