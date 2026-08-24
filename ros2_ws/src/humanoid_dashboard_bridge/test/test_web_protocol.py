import math
from pathlib import Path
from types import SimpleNamespace

import msgpack
import pytest

from humanoid_dashboard_bridge.web_protocol import (
    AssetPolicy,
    LatestWinsBuffer,
    ProtocolError,
    encode_grid,
    pack_envelope,
    unpack_command,
    voxel_downsample,
)


def command(name, payload=None, request_id="req-1"):
    return msgpack.packb({"v": 1, "type": "command", "request_id": request_id,
                          "command": name, "payload": payload or {}}, use_bin_type=True)


def test_messagepack_envelope_and_command_allowlist():
    packed = pack_envelope("map", 4, {"sec": 2, "nanosec": 3}, "map", {"ok": True})
    assert msgpack.unpackb(packed, raw=False) == {
        "v": 1, "type": "map", "seq": 4, "stamp": {"sec": 2, "nanosec": 3},
        "frame_id": "map", "payload": {"ok": True},
    }
    assert unpack_command(command("cancel"))["command"] == "cancel"
    with pytest.raises(ProtocolError, match="not allowed"):
        unpack_command(command("publish_topic"))
    with pytest.raises(ProtocolError, match="does not accept"):
        unpack_command(command("confirm", {"service": "/anything"}))


def test_goal_payload_rejects_invalid_values():
    good = {"frame_id": "map", "x": 1.0, "y": -2.0, "yaw": math.pi}
    assert unpack_command(command("goal_preview", good))["payload"] == good
    for bad in ({**good, "frame_id": "odom"}, {**good, "x": math.nan},
                {**good, "topic": "/cmd_vel"}):
        with pytest.raises(ProtocolError):
            unpack_command(command("goal_preview", bad))


def test_signed_occupancy_encoding():
    pose = SimpleNamespace(position=SimpleNamespace(x=1, y=2, z=0),
                           orientation=SimpleNamespace(x=0, y=0, z=0, w=1))
    info = SimpleNamespace(width=2, height=2, resolution=0.05, origin=pose)
    encoded = encode_grid(SimpleNamespace(info=info, data=[-1, 0, 50, 100]))
    assert encoded["encoding"] == "signed_i8"
    assert encoded["data"] == bytes([255, 0, 50, 100])


def test_voxel_filter_and_limit():
    points = [(0.01, 0, 0), (0.09, 0, 0), (0.11, 0, 0),
              (math.nan, 0, 0), (1, 1, 1)]
    assert voxel_downsample(points, 0.1, 2) == [points[0], points[2]]


def test_latest_wins_buffer_stays_bounded():
    queue = LatestWinsBuffer(2)
    queue.put("tf", b"old")
    queue.put("tf", b"new")
    queue.put("map", b"map")
    queue.put("path", b"path")
    assert len(queue) == 2
    assert queue.pop() == b"map"
    assert queue.pop() == b"path"


def test_web_gateway_does_not_shadow_rclpy_node_collections():
    source = (Path(__file__).parents[1] / "humanoid_dashboard_bridge" /
              "web_gateway.py").read_text(encoding="utf-8")
    assert "self._clients =" not in source
    assert "self._services =" not in source


def test_asset_policy_blocks_packages_suffixes_and_traversal(tmp_path: Path):
    root = tmp_path / "share"
    (root / "meshes").mkdir(parents=True)
    policy = AssetPolicy({"humanoid_description": root}, frozenset({"humanoid_description"}))
    assert policy.resolve("humanoid_description", "meshes/body.STL") == root / "meshes/body.STL"
    for package, path in (("other", "meshes/body.stl"),
                          ("humanoid_description", "../../etc/passwd"),
                          ("humanoid_description", "config/secret.yaml")):
        with pytest.raises(ProtocolError):
            policy.resolve(package, path)
