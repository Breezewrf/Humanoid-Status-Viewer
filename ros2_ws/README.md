# Humanoid dashboard ROS 2 workspace

This ROS 2 Humble workspace is separate from the Flask `uv` environment. It
runs the existing Nav2 safety Gateway and a restricted telemetry Web Gateway.

## Robot prerequisites

```bash
sudo apt install ros-humble-nav2-msgs ros-humble-map-msgs \
  ros-humble-sensor-msgs-py python3-aiohttp python3-msgpack
source /opt/ros/humble/setup.bash
cd ros2_ws
rosdep install --from-paths src --ignore-src -r -y
PYTHONNOUSERSITE=1 colcon build --symlink-install
source install/setup.bash
```

For an Agibot X2, source its `aimdk_msgs` overlay before this workspace. The
Web Gateway then automatically merges the four HAL joint arrays and forwards
both HAL IMUs:

```bash
source /opt/ros/humble/setup.bash
source /home/breeze/Desktop/workplace/Humanoid/Agibot_X2/install/setup.bash
source /home/breeze/Desktop/workplace/Humanoid/humanoid_status_viewer/ros2_ws/install/setup.bash
```

The supported X2 inputs are
`/aima/hal/joint/{arm,head,leg,waist}/state` (`aimdk_msgs/msg/JointStateArray`)
and `/aima/hal/imu/{chest,torso}/state` (`sensor_msgs/msg/Imu`). Standard
`/joint_states` remains the fallback when the X2 message package is absent or
`enable_x2_hal:=false` is passed to launch.

## Run

An existing, readable URDF file is mandatory. Relative meshes beside the URDF
are served through the restricted `robot_description` asset root. Add only
extra ROS mesh packages to the optional comma-separated asset allowlist.

```bash
ros2 launch humanoid_dashboard_bridge humanoid_dashboard.launch.py \
  robot_description_file:=/absolute/path/to/humanoid.urdf \
  camera_health_url:=http://127.0.0.1:5000/healthz \
  camera_viewer_url:=http://ROBOT_IP:5000/
```

For the Agibot X2 in this repository, use:

```bash
ros2 launch humanoid_dashboard_bridge humanoid_dashboard.launch.py \
  robot_description_file:=/home/breeze/Desktop/workplace/Humanoid/dex_teleop/assets/X2/x2_ultra.urdf
```

If the URDF references a separate installed ROS package, append for example
`asset_packages:=humanoid_description`. Do not pass `asset_packages:=''`;
simply omit the argument when no extra package is needed.

Then open only `http://ROBOT_IP:5000`. The page derives
`ws://ROBOT_IP:8765/ws` from the current hostname. `GET /healthz` reports Web
Gateway liveness, and `/assets/{package}/{path}` serves only allowlisted mesh
and texture types within explicit ROS package roots.

The WebSocket uses MessagePack protocol v1. It has no arbitrary subscription,
publish, service or parameter APIs. The only accepted browser commands are
`goal_preview`, `confirm`, `clear_preview` and `cancel`. A preview never moves
the robot; the navigation Gateway validates it and requires Confirm before
sending a Nav2 action goal. Losing the browser connection does not cancel an
accepted Nav2 task.

Keep both ports on a trusted LAN or VPN. This first version does not provide
TLS or login and must not be exposed directly to the internet.

## Acceptance testing

```bash
ros2 run humanoid_dashboard_bridge fake_nav2_server
ros2 launch humanoid_dashboard_bridge humanoid_dashboard.launch.py \
  robot_description_file:=/absolute/path/to/humanoid.urdf
```

Open the Flask page and verify that drag-to-preview does not move the robot,
Confirm starts the fake action, and Cancel stops it. Refresh the page during an
active goal to verify that retained state is restored and the goal continues.

Run package tests with:

```bash
colcon test --packages-select humanoid_dashboard_bridge
colcon test-result --verbose
```
