import math
from types import SimpleNamespace

from humanoid_dashboard_bridge.x2_adapter import X2JointAggregator


def joint(name, position, velocity=0.0, effort=0.0, error_code=0):
    return SimpleNamespace(name=name, position=position, velocity=velocity,
                           effort=effort, error_code=error_code)


def test_merges_x2_areas_by_joint_name():
    aggregator = X2JointAggregator()
    aggregator.update([joint("left_knee_joint", 0.4, 0.1)])
    aggregator.update([joint("head_yaw_joint", -0.2, error_code=3)])
    payload = aggregator.payload()
    assert payload["name"] == ["head_yaw_joint", "left_knee_joint"]
    assert payload["position"] == [-0.2, 0.4]
    assert payload["error_code"] == [3, 0]
    assert payload["source"] == "agibot_x2_hal"


def test_updates_existing_joint_and_rejects_invalid_values():
    aggregator = X2JointAggregator()
    aggregator.update([joint("waist_yaw_joint", 0.1), joint("bad", math.nan)])
    aggregator.update([joint("waist_yaw_joint", 0.3)])
    assert len(aggregator) == 1
    assert aggregator.payload()["position"] == [0.3]
