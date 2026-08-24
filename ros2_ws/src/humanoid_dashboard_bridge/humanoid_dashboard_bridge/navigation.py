from __future__ import annotations

import math
import posixpath
import xml.etree.ElementTree as ET
from dataclasses import dataclass


@dataclass(frozen=True)
class PoseValues:
    frame_id: str
    x: float
    y: float
    z: float
    qx: float
    qy: float
    qz: float
    qw: float


def validate_pose(pose: PoseValues, map_frame: str) -> str | None:
    """Return a user-facing validation error, or None for a safe goal."""
    if pose.frame_id != map_frame:
        return f"goal frame must be '{map_frame}', got '{pose.frame_id or '<empty>'}'"
    values = (pose.x, pose.y, pose.z, pose.qx, pose.qy, pose.qz, pose.qw)
    if not all(math.isfinite(value) for value in values):
        return "goal contains a non-finite coordinate or quaternion"
    norm = math.sqrt(pose.qx**2 + pose.qy**2 + pose.qz**2 + pose.qw**2)
    if norm < 1e-6 or abs(norm - 1.0) > 1e-3:
        return f"goal quaternion must be normalized (norm={norm:.6f})"
    return None


def quaternion_yaw(qz: float, qw: float, qx: float = 0.0, qy: float = 0.0) -> float:
    return math.atan2(2.0 * (qw * qz + qx * qy), 1.0 - 2.0 * (qy * qy + qz * qz))


def rewrite_relative_assets(description: str,
                            package_alias: str = "robot_description") -> str:
    """Route safe URDF-relative mesh/texture paths through the asset endpoint."""
    root = ET.fromstring(description)
    for tag in ("mesh", "texture"):
        for element in root.iter(tag):
            filename = element.get("filename", "").strip()
            if not filename or "://" in filename or filename.startswith("/"):
                continue
            normalized = posixpath.normpath(filename.replace("\\", "/"))
            if normalized == ".." or normalized.startswith("../"):
                raise ValueError(f"URDF {tag} path escapes its directory: {filename}")
            element.set("filename", f"package://{package_alias}/{normalized}")
    return ET.tostring(root, encoding="unicode")
