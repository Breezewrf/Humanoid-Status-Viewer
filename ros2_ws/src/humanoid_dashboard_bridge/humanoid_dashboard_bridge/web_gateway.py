from __future__ import annotations

import asyncio
import math
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import WSMsgType, web
from ament_index_python.packages import get_package_share_directory
from geometry_msgs.msg import PoseStamped
from humanoid_dashboard_msgs.msg import NavigationStatus, SystemStatus
from map_msgs.msg import OccupancyGridUpdate
from nav_msgs.msg import OccupancyGrid, Path as NavPath
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
import rclpy
from sensor_msgs.msg import JointState, PointCloud2
from sensor_msgs.msg import Imu
from sensor_msgs_py import point_cloud2
from std_msgs.msg import String
from std_srvs.srv import Trigger
from tf2_msgs.msg import TFMessage

from .web_protocol import (
    AssetPolicy,
    LatestWinsBuffer,
    ProtocolError,
    encode_grid,
    pack_envelope,
    stamp_dict,
    unpack_command,
    voxel_downsample,
)
from .x2_adapter import X2JointAggregator


def _pose(pose: Any) -> dict[str, list[float]]:
    return {
        "position": [pose.position.x, pose.position.y, pose.position.z],
        "orientation": [pose.orientation.x, pose.orientation.y, pose.orientation.z,
                        pose.orientation.w],
    }


def _header(message: Any) -> tuple[dict[str, int], str]:
    return stamp_dict(message.header.stamp), message.header.frame_id


class ClientChannel:
    def __init__(self, capacity: int = 32) -> None:
        self.buffer = LatestWinsBuffer(capacity)
        self.event = asyncio.Event()

    def put(self, key: str, data: bytes) -> None:
        self.buffer.put(key, data)
        self.event.set()

    async def get(self) -> bytes:
        while True:
            value = self.buffer.pop()
            if value is not None:
                if len(self.buffer) == 0:
                    self.event.clear()
                return value
            self.event.clear()
            await self.event.wait()


class WebGateway(Node):
    """Read-only ROS telemetry gateway with four explicitly allowed commands."""

    def __init__(self) -> None:
        super().__init__("humanoid_web_gateway")
        self.declare_parameter("host", "0.0.0.0")
        self.declare_parameter("port", 8765)
        self.declare_parameter("map_frame", "map")
        self.declare_parameter("asset_packages", "humanoid_description")
        self.declare_parameter("robot_description_file", "")
        self.declare_parameter("pointcloud_voxel_size", 0.1)
        self.declare_parameter("pointcloud_max_points", 100000)
        self.declare_parameter("pointcloud_max_hz", 2.0)
        self.declare_parameter("enable_x2_hal", True)

        self._callbacks = ReentrantCallbackGroup()
        self._sequence = 0
        self._sequence_lock = threading.Lock()
        self._retained_lock = threading.Lock()
        self._retained: dict[str, bytes] = {}
        # Do not use rclpy.Node's reserved _clients/_services attributes.
        self._ws_clients: set[ClientChannel] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner: web.AppRunner | None = None
        self._last_tf_emit = 0.0
        self._last_joint_emit = 0.0
        self._last_imu_emit = {"chest": 0.0, "torso": 0.0}
        self._last_cloud_emit = 0.0
        self._tf_cache: dict[str, dict[str, dict[str, Any]]] = {"tf": {}, "tf_static": {}}
        self._grid_cache: dict[str, tuple[dict[str, int], str, dict[str, Any]]] = {}
        self._x2_joints = X2JointAggregator()
        self._x2_joint_lock = threading.Lock()
        self._x2_hal_active = False
        self._map_frame = str(self.get_parameter("map_frame").value)

        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        sensor_qos = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)
        self._preview_pub = self.create_publisher(
            PoseStamped, "/dashboard/navigation/goal_preview", 10)
        self._command_clients = {
            name: self.create_client(Trigger, f"/dashboard/navigation/{name}",
                                     callback_group=self._callbacks)
            for name in ("confirm", "clear_preview", "cancel")
        }

        self.create_subscription(TFMessage, "/tf", self._on_tf, sensor_qos,
                                 callback_group=self._callbacks)
        self.create_subscription(TFMessage, "/tf_static", self._on_tf_static, latched,
                                 callback_group=self._callbacks)
        self.create_subscription(JointState, "/joint_states", self._on_joint_states, sensor_qos,
                                 callback_group=self._callbacks)
        self._subscribe_x2_hal(sensor_qos)
        self.create_subscription(OccupancyGrid, "/map", lambda msg: self._on_grid("map", msg),
                                 latched, callback_group=self._callbacks)
        self._subscribe_costmaps(latched)
        self.create_subscription(NavPath, "/plan", lambda msg: self._on_path("global_path", msg),
                                 5, callback_group=self._callbacks)
        self.create_subscription(NavPath, "/local_plan", lambda msg: self._on_path("local_path", msg),
                                 5, callback_group=self._callbacks)
        self.create_subscription(PointCloud2, "/map_points", self._on_cloud, sensor_qos,
                                 callback_group=self._callbacks)
        self.create_subscription(NavigationStatus, "/dashboard/navigation/status",
                                 self._on_navigation, latched, callback_group=self._callbacks)
        self.create_subscription(SystemStatus, "/dashboard/system/status",
                                 self._on_system, latched, callback_group=self._callbacks)
        self.create_subscription(String, "/dashboard/robot_description", self._on_description,
                                 latched, callback_group=self._callbacks)

        self._assets = self._make_asset_policy()
        self._server_thread = threading.Thread(target=self._run_server, daemon=True)
        self._server_thread.start()

    def _subscribe_x2_hal(self, sensor_qos: QoSProfile) -> None:
        if not bool(self.get_parameter("enable_x2_hal").value):
            return
        try:
            from aimdk_msgs.msg import JointStateArray
        except ImportError:
            self.get_logger().warning(
                "Agibot X2 HAL adapter disabled: aimdk_msgs is unavailable. "
                "Source the Agibot_X2 install/setup.bash before launching.")
            return
        self._x2_hal_active = True
        for area in ("arm", "head", "leg", "waist"):
            self.create_subscription(
                JointStateArray, f"/aima/hal/joint/{area}/state",
                self._on_x2_joint_states, sensor_qos, callback_group=self._callbacks)
        self.create_subscription(
            Imu, "/aima/hal/imu/chest/state",
            lambda msg: self._on_x2_imu("chest", msg), sensor_qos,
            callback_group=self._callbacks)
        self.create_subscription(
            Imu, "/aima/hal/imu/torso/state",
            lambda msg: self._on_x2_imu("torso", msg), sensor_qos,
            callback_group=self._callbacks)
        self.get_logger().info("Agibot X2 HAL joint and IMU adapters enabled")

    def _subscribe_costmaps(self, latched: QoSProfile) -> None:
        topics = {
            "global_costmap": "/global_costmap/costmap",
            "local_costmap": "/local_costmap/costmap",
        }
        for key, topic in topics.items():
            self.create_subscription(OccupancyGrid, topic,
                                     lambda msg, key=key: self._on_grid(key, msg), latched,
                                     callback_group=self._callbacks)
            self.create_subscription(OccupancyGridUpdate, topic + "_updates",
                                     lambda msg, key=key: self._on_grid_update(key, msg), 10,
                                     callback_group=self._callbacks)

    def _make_asset_policy(self) -> AssetPolicy:
        configured = str(self.get_parameter("asset_packages").value)
        allowed = frozenset(value.strip() for value in configured.split(",") if value.strip())
        roots: dict[str, Path] = {}
        for package in allowed:
            try:
                roots[package] = Path(get_package_share_directory(package))
            except Exception as exc:
                self.get_logger().warning(f"Asset package {package!r} is unavailable: {exc}")
        description_file = Path(str(self.get_parameter("robot_description_file").value))
        if description_file.is_file():
            roots["robot_description"] = description_file.resolve().parent
            allowed = allowed | {"robot_description"}
        return AssetPolicy(roots, frozenset(allowed))

    def _next_sequence(self) -> int:
        with self._sequence_lock:
            self._sequence += 1
            return self._sequence

    def _emit(self, key: str, stamp: dict[str, int] | None, frame_id: str,
              payload: Any, *, retain: bool = True) -> None:
        data = pack_envelope(key, self._next_sequence(), stamp, frame_id, payload)
        if retain:
            with self._retained_lock:
                self._retained[key] = data
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._fanout, key, data)

    def _fanout(self, key: str, data: bytes) -> None:
        for client in tuple(self._ws_clients):
            client.put(key, data)

    @staticmethod
    def _throttled(last: float, hz: float) -> tuple[bool, float]:
        now = time.monotonic()
        return now - last < 1.0 / hz, now

    def _on_tf(self, message: TFMessage) -> None:
        skipped, now = self._throttled(self._last_tf_emit, 30.0)
        if skipped:
            return
        self._last_tf_emit = now
        self._emit_tf("tf", message)

    def _on_tf_static(self, message: TFMessage) -> None:
        self._emit_tf("tf_static", message)

    def _emit_tf(self, key: str, message: TFMessage) -> None:
        cache = self._tf_cache[key]
        stamp = None
        for item in message.transforms:
            stamp = stamp_dict(item.header.stamp)
            cache[item.child_frame_id] = {
                "parent": item.header.frame_id,
                "child": item.child_frame_id,
                "translation": [item.transform.translation.x, item.transform.translation.y,
                                item.transform.translation.z],
                "rotation": [item.transform.rotation.x, item.transform.rotation.y,
                             item.transform.rotation.z, item.transform.rotation.w],
            }
        self._emit(key, stamp, "", {"transforms": list(cache.values())})

    def _on_joint_states(self, message: JointState) -> None:
        if self._x2_hal_active:
            return
        skipped, now = self._throttled(self._last_joint_emit, 30.0)
        if skipped:
            return
        self._last_joint_emit = now
        stamp, frame = _header(message)
        self._emit("joint_states", stamp, frame, {
            "name": list(message.name), "position": list(message.position),
            "velocity": list(message.velocity), "effort": list(message.effort),
        })

    def _on_x2_joint_states(self, message: Any) -> None:
        with self._x2_joint_lock:
            self._x2_joints.update(message.joints)
            skipped, now = self._throttled(self._last_joint_emit, 30.0)
            if skipped:
                return
            self._last_joint_emit = now
            payload = self._x2_joints.payload()
        header = message.header
        stamp = stamp_dict(header.meas_stamp if header.meas_stamp.sec or
                           header.meas_stamp.nanosec else header.stamp)
        self._emit("joint_states", stamp, header.frame_id, payload)

    def _on_x2_imu(self, location: str, message: Imu) -> None:
        skipped, now = self._throttled(self._last_imu_emit[location], 30.0)
        if skipped:
            return
        self._last_imu_emit[location] = now
        stamp, frame = _header(message)
        self._emit(f"imu_{location}", stamp, frame, {
            "orientation": [message.orientation.x, message.orientation.y,
                            message.orientation.z, message.orientation.w],
            "orientation_covariance": list(message.orientation_covariance),
            "angular_velocity": [message.angular_velocity.x, message.angular_velocity.y,
                                 message.angular_velocity.z],
            "angular_velocity_covariance": list(message.angular_velocity_covariance),
            "linear_acceleration": [message.linear_acceleration.x,
                                    message.linear_acceleration.y,
                                    message.linear_acceleration.z],
            "linear_acceleration_covariance": list(message.linear_acceleration_covariance),
            "source": "agibot_x2_hal",
        })

    def _on_grid(self, key: str, message: OccupancyGrid) -> None:
        stamp, frame = _header(message)
        payload = encode_grid(message)
        self._grid_cache[key] = (stamp, frame, payload)
        self._emit(key, stamp, frame, payload)

    def _on_grid_update(self, key: str, message: OccupancyGridUpdate) -> None:
        stamp, frame = _header(message)
        update = {
            "x": message.x, "y": message.y, "width": message.width, "height": message.height,
            "encoding": "signed_i8", "data": bytes(value & 0xFF for value in message.data),
        }
        cached = self._grid_cache.get(key)
        if cached:
            _, base_frame, payload = cached
            if (message.x + message.width <= payload["width"] and
                    message.y + message.height <= payload["height"]):
                data = bytearray(payload["data"])
                for row in range(message.height):
                    source = row * message.width
                    target = (message.y + row) * payload["width"] + message.x
                    data[target:target + message.width] = update["data"][source:source + message.width]
                payload["data"] = bytes(data)
                self._grid_cache[key] = (stamp, base_frame, payload)
        self._emit(key + "_update", stamp, frame, update, retain=False)
        cached = self._grid_cache.get(key)
        if cached:
            cached_stamp, cached_frame, payload = cached
            retained = pack_envelope(key, self._next_sequence(), cached_stamp, cached_frame, payload)
            with self._retained_lock:
                self._retained[key] = retained

    def _on_path(self, key: str, message: NavPath) -> None:
        stamp, frame = _header(message)
        points = [[item.pose.position.x, item.pose.position.y, item.pose.position.z]
                  for item in message.poses]
        self._emit(key, stamp, frame, {"points": points})

    def _on_cloud(self, message: PointCloud2) -> None:
        max_hz = float(self.get_parameter("pointcloud_max_hz").value)
        skipped, now = self._throttled(self._last_cloud_emit, max_hz)
        if skipped:
            return
        self._last_cloud_emit = now
        try:
            raw = point_cloud2.read_points(message, field_names=("x", "y", "z"),
                                           skip_nans=True)
            points = voxel_downsample(raw,
                float(self.get_parameter("pointcloud_voxel_size").value),
                int(self.get_parameter("pointcloud_max_points").value))
            packed = b"".join(struct.pack("<fff", float(p[0]), float(p[1]), float(p[2]))
                              for p in points)
            stamp, frame = _header(message)
            self._emit("pointcloud", stamp, frame,
                       {"encoding": "float32_le_xyz", "count": len(points), "data": packed})
        except Exception as exc:
            self.get_logger().warning(f"Ignoring invalid /map_points message: {exc}")

    def _on_navigation(self, message: NavigationStatus) -> None:
        preview_stamp, preview_frame = _header(message.preview_goal)
        goal_stamp, goal_frame = _header(message.goal)
        self._emit("navigation_status", stamp_dict(message.stamp), self._map_frame, {
            "state": int(message.state), "state_text": message.state_text,
            "preview_valid": bool(message.preview_valid),
            "preview_seconds_remaining": float(message.preview_seconds_remaining),
            "preview": {"stamp": preview_stamp, "frame_id": preview_frame,
                        **_pose(message.preview_goal.pose)},
            "goal_active": bool(message.goal_active),
            "goal": {"stamp": goal_stamp, "frame_id": goal_frame, **_pose(message.goal.pose)},
            "remaining_distance": float(message.remaining_distance),
            "estimated_time_remaining": float(message.estimated_time_remaining),
            "error": message.error,
        })

    def _on_system(self, message: SystemStatus) -> None:
        self._emit("system_status", stamp_dict(message.stamp), "", {
            "gateway_online": bool(message.gateway_online),
            "nav2_available": bool(message.nav2_available),
            "camera_online": bool(message.camera_online), "detail": message.detail,
        })

    def _on_description(self, message: String) -> None:
        self._emit("robot_description", None, "", {"urdf": message.data})

    def _run_server(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        app = web.Application(client_max_size=64 * 1024)
        app.router.add_get("/healthz", self._health)
        app.router.add_get("/ws", self._websocket)
        app.router.add_get("/assets/{package}/{path:.*}", self._asset)
        self._runner = web.AppRunner(app)
        loop.run_until_complete(self._runner.setup())
        site = web.TCPSite(self._runner, str(self.get_parameter("host").value),
                           int(self.get_parameter("port").value))
        loop.run_until_complete(site.start())
        self.get_logger().info(f"Web Gateway listening on {self.get_parameter('host').value}:"
                               f"{self.get_parameter('port').value}")
        loop.run_forever()
        loop.close()

    async def _health(self, _request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "protocol": 1})

    async def _asset(self, request: web.Request) -> web.StreamResponse:
        try:
            target = self._assets.resolve(request.match_info["package"],
                                          request.match_info["path"])
        except ProtocolError as exc:
            raise web.HTTPForbidden(text=str(exc)) from exc
        if not target.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(target, headers={
            "Cache-Control": "public, max-age=3600",
            "Access-Control-Allow-Origin": "*",
        })

    async def _websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(protocols=("humanoid.msgpack.v1",), max_msg_size=64 * 1024)
        await ws.prepare(request)
        client = ClientChannel()
        self._ws_clients.add(client)
        with self._retained_lock:
            snapshot = tuple(self._retained.items())
        for key, data in snapshot:
            client.put(key, data)
        writer = asyncio.create_task(self._write_client(ws, client))
        try:
            async for message in ws:
                if message.type == WSMsgType.BINARY:
                    await self._handle_command(ws, message.data)
                elif message.type in (WSMsgType.TEXT, WSMsgType.ERROR):
                    await self._send_ack(ws, "", False, "binary MessagePack frames are required")
        finally:
            writer.cancel()
            self._ws_clients.discard(client)
        return ws

    async def _write_client(self, ws: web.WebSocketResponse, client: ClientChannel) -> None:
        try:
            while not ws.closed:
                await ws.send_bytes(await client.get())
        except (asyncio.CancelledError, ConnectionError):
            pass

    async def _handle_command(self, ws: web.WebSocketResponse, data: bytes) -> None:
        try:
            command = unpack_command(data)
        except ProtocolError as exc:
            await self._send_ack(ws, "", False, str(exc))
            return
        request_id = command["request_id"]
        name = command["command"]
        if name == "goal_preview":
            payload = command["payload"]
            message = PoseStamped()
            message.header.stamp = self.get_clock().now().to_msg()
            message.header.frame_id = self._map_frame
            message.pose.position.x = float(payload["x"])
            message.pose.position.y = float(payload["y"])
            message.pose.orientation.z = math.sin(float(payload["yaw"]) / 2.0)
            message.pose.orientation.w = math.cos(float(payload["yaw"]) / 2.0)
            self._preview_pub.publish(message)
            await self._send_ack(ws, request_id, True, "preview submitted for validation")
            return
        client = self._command_clients[name]
        if not client.service_is_ready():
            await self._send_ack(ws, request_id, False, f"{name} service is unavailable")
            return
        future = client.call_async(Trigger.Request())
        try:
            response_future = asyncio.get_running_loop().create_future()
            event_loop = asyncio.get_running_loop()

            def resolve(value=None, error=None) -> None:
                if response_future.done():
                    return
                if error is not None:
                    response_future.set_exception(error)
                else:
                    response_future.set_result(value)

            def complete(ros_future) -> None:
                try:
                    response = ros_future.result()
                except Exception as exc:
                    event_loop.call_soon_threadsafe(resolve, None, exc)
                else:
                    event_loop.call_soon_threadsafe(resolve, response, None)

            future.add_done_callback(complete)
            response = await asyncio.wait_for(response_future, timeout=3.0)
            await self._send_ack(ws, request_id, bool(response.success), response.message)
        except Exception as exc:
            await self._send_ack(ws, request_id, False, f"{name} failed: {exc}")

    async def _send_ack(self, ws: web.WebSocketResponse, request_id: str,
                        success: bool, message: str) -> None:
        data = pack_envelope("command_ack", self._next_sequence(), None, "", {
            "request_id": request_id, "success": success, "message": message,
        })
        await ws.send_bytes(data)

    def destroy_node(self) -> bool:
        if self._loop and self._loop.is_running():
            if self._runner:
                cleanup = asyncio.run_coroutine_threadsafe(self._runner.cleanup(), self._loop)
                try:
                    cleanup.result(timeout=3.0)
                except Exception as exc:
                    self.get_logger().warning(f"Web server cleanup did not complete: {exc}")
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._server_thread.join(timeout=3.0)
        return super().destroy_node()


def main(args=None) -> None:
    rclpy.init(args=args)
    node = WebGateway()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
