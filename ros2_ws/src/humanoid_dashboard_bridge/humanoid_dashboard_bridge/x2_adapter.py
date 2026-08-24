"""ROS-independent Agibot X2 HAL state aggregation helpers."""
from __future__ import annotations

import math
from typing import Any, Iterable


class X2JointAggregator:
    """Merge the arm/head/leg/waist JointStateArray streams by joint name."""

    def __init__(self) -> None:
        self._joints: dict[str, tuple[float, float, float, int]] = {}

    def update(self, joints: Iterable[Any]) -> None:
        for joint in joints:
            name = str(joint.name).strip()
            values = (float(joint.position), float(joint.velocity), float(joint.effort))
            if not name or not all(math.isfinite(value) for value in values):
                continue
            self._joints[name] = (*values, int(joint.error_code))

    def payload(self) -> dict[str, Any]:
        names = sorted(self._joints)
        return {
            "name": names,
            "position": [self._joints[name][0] for name in names],
            "velocity": [self._joints[name][1] for name in names],
            "effort": [self._joints[name][2] for name in names],
            "error_code": [self._joints[name][3] for name in names],
            "source": "agibot_x2_hal",
        }

    def __len__(self) -> int:
        return len(self._joints)
