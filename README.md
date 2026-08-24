# Humanoid Status Viewer

A single-page Chinese operations console for camera, localization and Nav2
navigation. Operators open only `http://ROBOT_IP:5000`; the page connects to a
restricted robot-side ROS Web Gateway on port 8765 automatically.

## Features

- Discovers capture-capable `/dev/video*` nodes and prefers stable
  `/dev/v4l/by-id` paths.
- Enumerates FOURCC formats, resolutions, and frame rates with V4L2 ioctls.
- Shares one `cv2.VideoCapture` and one JPEG encoding pass between all viewers.
- Supports format, resolution, FPS, and JPEG quality changes from the browser.
- Reports the configuration actually accepted by the camera driver.
- Drops old frames for slow clients and reconnects after camera read failures.
- Handles an empty device list and USB camera hot-plugging.
- Renders map, global/local costmaps and paths in a local Three.js scene.
- Loads the robot URDF and drives its pose/joints from TF, standard JointState,
  or the Agibot X2 arm/head/leg/waist HAL state topics.
- Uses a confirm-first goal workflow: map gestures create a candidate only.
- Ships all browser dependencies locally; robot runtime needs no npm or CDN.

## Install

Python 3.10 or newer is required. With [uv](https://docs.astral.sh/uv/):

```bash
uv sync --extra dev
```

The robot user must be allowed to open its video devices. On typical Linux
systems this means membership in the `video` group:

```bash
sudo usermod -aG video "$USER"
```

Log out and back in after changing group membership.

## Run

For local development:

```bash
uv run humanoid-status-viewer
```

The default address is `http://0.0.0.0:5000`. It can be changed with:

```bash
HUMANOID_VIEWER_HOST=127.0.0.1 HUMANOID_VIEWER_PORT=8080 uv run humanoid-status-viewer
```

For robot deployment, use one Gunicorn process with multiple threads:

```bash
uv run gunicorn --workers 1 --threads 8 --bind 0.0.0.0:5000 \
  humanoid_status_viewer.app:create_app\(\)
```

Do not increase the worker process count. Each process has its own memory and
would try to open the same camera independently. Scale client handling with
threads instead.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/healthz` | Server liveness |
| `GET` | `/api/cameras` | Camera capabilities and current status |
| `POST` | `/api/cameras/refresh` | Force device discovery |
| `GET` | `/api/cameras/{id}/status` | Capture and stream telemetry |
| `PUT` | `/api/cameras/{id}/config` | Apply capture configuration |
| `GET` | `/stream/{id}.mjpg` | Browser-compatible MJPEG stream |

Configuration example:

```json
{
  "pixel_format": "MJPG",
  "width": 1280,
  "height": 720,
  "fps": 30,
  "jpeg_quality": 80
}
```

## Tests

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run pytest -q
```

Disabling plugin auto-loading keeps globally installed ROS pytest plugins from
being injected into this ROS-independent project.

## Format Notes

MJPG and YUYV cameras are suitable for the built-in MJPEG endpoint. OpenCV
decodes the capture frame to BGR and the service encodes one JPEG shared by all
clients. Raw MJPG passthrough is not currently enabled because OpenCV does not
consistently expose the original compressed packet through `VideoCapture`.

H264 and H265 support depends on how OpenCV was built and on the camera driver.
For cameras that only provide those formats, a future GStreamer or FFmpeg
capture backend is preferable to silently relying on platform-specific OpenCV
behavior.

Useful Linux diagnostics:

```bash
v4l2-ctl --list-devices
v4l2-ctl --device /dev/video0 --list-formats-ext
```

## ROS navigation dashboard

[`ros2_ws`](ros2_ws/README.md) contains the ROS 2 Humble messages, confirm-first
Nav2 safety Gateway, restricted MessagePack Web Gateway and fake Nav2 server.
The camera remains on Flask/MJPEG and is not sent through ROS WebSocket.

Build the browser bundle only when changing `frontend/src`:

```bash
cd frontend
npm ci
npm run build
```

The generated `humanoid_status_viewer/static/app.js` is committed and deployed
with the Python package. Production robots do not need Node.js or internet
access. Ports 5000 and 8765 are intended only for a trusted LAN or VPN and must
not be exposed directly to the public internet.
