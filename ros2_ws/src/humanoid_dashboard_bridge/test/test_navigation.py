import math

from humanoid_dashboard_bridge.navigation import (
    PoseValues, quaternion_yaw, rewrite_relative_assets, validate_pose,
)


def pose(**changes):
    values = dict(frame_id="map", x=1.0, y=2.0, z=0.0, qx=0.0, qy=0.0, qz=0.0, qw=1.0)
    values.update(changes)
    return PoseValues(**values)


def test_valid_pose():
    assert validate_pose(pose(), "map") is None


def test_rejects_frame_nonfinite_and_bad_quaternion():
    assert "frame" in validate_pose(pose(frame_id="odom"), "map")
    assert "non-finite" in validate_pose(pose(x=math.inf), "map")
    assert "normalized" in validate_pose(pose(qw=0.0), "map")
    assert "normalized" in validate_pose(pose(qw=2.0), "map")


def test_yaw_conversion():
    assert math.isclose(quaternion_yaw(math.sqrt(0.5), math.sqrt(0.5)), math.pi / 2)


def test_relative_urdf_assets_use_restricted_virtual_package():
    urdf = '<robot name="x"><link name="base"><visual><geometry>' \
           '<mesh filename="./meshes/body.STL"/></geometry></visual></link></robot>'
    rewritten = rewrite_relative_assets(urdf)
    assert 'filename="package://robot_description/meshes/body.STL"' in rewritten


def test_relative_urdf_assets_cannot_escape_description_directory():
    urdf = '<robot name="x"><link name="base"><visual><geometry>' \
           '<mesh filename="../secret.STL"/></geometry></visual></link></robot>'
    try:
        rewrite_relative_assets(urdf)
    except ValueError as error:
        assert "escapes" in str(error)
    else:
        raise AssertionError("traversal path was accepted")
