from __future__ import annotations

import copy
import math
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import rclpy
from geometry_msgs.msg import PoseStamped
from humanoid_dashboard_msgs.msg import NavigationStatus, SystemStatus
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.duration import Duration
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from std_srvs.srv import Trigger
from visualization_msgs.msg import Marker

from .navigation import PoseValues, rewrite_relative_assets, validate_pose


class DashboardGateway(Node):
    def __init__(self) -> None:
        super().__init__("humanoid_dashboard_gateway")
        self.declare_parameter("map_frame", "map")
        self.declare_parameter("navigate_to_pose_action", "/navigate_to_pose")
        self.declare_parameter("preview_timeout_sec", 30.0)
        self.declare_parameter("camera_health_url", "http://127.0.0.1:5000/healthz")
        self.declare_parameter("camera_viewer_url", "http://127.0.0.1:5000/")
        self.declare_parameter("camera_health_timeout_sec", 0.75)
        self.declare_parameter("robot_description", "")
        self.declare_parameter("robot_description_file", "")

        self._map_frame = self.get_parameter("map_frame").value
        self._preview_timeout = float(self.get_parameter("preview_timeout_sec").value)
        self._preview: PoseStamped | None = None
        self._preview_deadline = None
        self._goal: PoseStamped | None = None
        self._goal_handle = None
        self._state = NavigationStatus.IDLE
        self._error = ""
        self._remaining_distance = math.nan
        self._eta = math.nan
        self._camera_online = False
        self._health_check_running = False
        self._lock = threading.RLock()
        self._callbacks = ReentrantCallbackGroup()

        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._status_pub = self.create_publisher(
            NavigationStatus, "/dashboard/navigation/status", latched
        )
        self._system_pub = self.create_publisher(SystemStatus, "/dashboard/system/status", latched)
        self._marker_pub = self.create_publisher(
            Marker, "/dashboard/navigation/preview_marker", latched
        )
        self._description_pub = self.create_publisher(
            String, "/dashboard/robot_description", latched
        )
        self.create_subscription(
            PoseStamped,
            "/dashboard/navigation/goal_preview",
            self._on_preview,
            10,
            callback_group=self._callbacks,
        )
        self.create_service(Trigger, "/dashboard/navigation/confirm", self._confirm,
                            callback_group=self._callbacks)
        self.create_service(Trigger, "/dashboard/navigation/cancel", self._cancel,
                            callback_group=self._callbacks)
        self.create_service(Trigger, "/dashboard/navigation/clear_preview", self._clear,
                            callback_group=self._callbacks)
        self._nav = ActionClient(
            self,
            NavigateToPose,
            self.get_parameter("navigate_to_pose_action").value,
            callback_group=self._callbacks,
        )

        self.create_timer(0.2, self._tick, callback_group=self._callbacks)
        self.create_timer(2.0, self._start_health_check, callback_group=self._callbacks)
        self._publish_description()
        self._publish_all()

    def _now_seconds(self) -> float:
        return self.get_clock().now().nanoseconds / 1e9

    @staticmethod
    def _pose_values(message: PoseStamped) -> PoseValues:
        p, q = message.pose.position, message.pose.orientation
        return PoseValues(message.header.frame_id, p.x, p.y, p.z, q.x, q.y, q.z, q.w)

    def _on_preview(self, message: PoseStamped) -> None:
        error = validate_pose(self._pose_values(message), self._map_frame)
        with self._lock:
            if error:
                # Never leave an older candidate confirmable after the operator
                # has attempted to replace it with an invalid one.
                self._preview = None
                self._preview_deadline = None
                if not self._is_goal_active():
                    self._state = NavigationStatus.IDLE
                self._error = error
                self._delete_marker()
                self.get_logger().warning("Rejected navigation preview: %s" % error)
            else:
                self._preview = copy.deepcopy(message)
                self._preview_deadline = self._now_seconds() + self._preview_timeout
                self._error = ""
                if not self._is_goal_active():
                    self._state = NavigationStatus.PREVIEW
                self._publish_marker(message)
            self._publish_navigation_status()

    def _confirm(self, _request: Trigger.Request, response: Trigger.Response) -> Trigger.Response:
        with self._lock:
            self._expire_preview()
            if self._is_goal_active():
                response.message = "a navigation goal is already active; cancel it first"
                return response
            if self._preview is None:
                response.message = "no valid, unexpired preview goal"
                return response
            if not self._nav.server_is_ready():
                response.message = "Nav2 navigate_to_pose action is unavailable"
                return response
            goal_pose = copy.deepcopy(self._preview)
            self._preview = None
            self._preview_deadline = None
            self._goal = goal_pose
            self._state = NavigationStatus.ACCEPTING
            self._error = ""
            self._delete_marker()
            self._publish_navigation_status()
        goal = NavigateToPose.Goal()
        goal.pose = goal_pose
        future = self._nav.send_goal_async(goal, feedback_callback=self._feedback)
        future.add_done_callback(self._goal_response)
        response.success = True
        response.message = "navigation goal submitted to Nav2"
        return response

    def _goal_response(self, future) -> None:
        with self._lock:
            try:
                handle = future.result()
            except Exception as exc:  # transport/middleware failure
                self._finish(NavigationStatus.FAILED, f"failed to send Nav2 goal: {exc}")
                return
            if not handle.accepted:
                self._finish(NavigationStatus.FAILED, "Nav2 rejected the goal")
                return
            self._goal_handle = handle
            self._state = NavigationStatus.ACTIVE
            self._publish_navigation_status()
            handle.get_result_async().add_done_callback(self._result)

    def _feedback(self, message) -> None:
        with self._lock:
            feedback = message.feedback
            self._remaining_distance = float(feedback.distance_remaining)
            duration = feedback.estimated_time_remaining
            self._eta = float(duration.sec) + float(duration.nanosec) / 1e9
            self._state = NavigationStatus.ACTIVE
            self._publish_navigation_status()

    def _result(self, future) -> None:
        from action_msgs.msg import GoalStatus
        with self._lock:
            try:
                wrapped = future.result()
                status = wrapped.status
                nav_error = getattr(wrapped.result, "error_msg", "")
            except Exception as exc:
                self._finish(NavigationStatus.FAILED, f"Nav2 result failed: {exc}")
                return
            if status == GoalStatus.STATUS_SUCCEEDED:
                self._finish(NavigationStatus.SUCCEEDED, "")
            elif status == GoalStatus.STATUS_CANCELED:
                self._finish(NavigationStatus.CANCELED, "")
            else:
                self._finish(NavigationStatus.FAILED, nav_error or f"Nav2 ended with status {status}")

    def _cancel(self, _request: Trigger.Request, response: Trigger.Response) -> Trigger.Response:
        with self._lock:
            if self._goal_handle is None or not self._is_goal_active():
                response.message = "no accepted active navigation goal"
                return response
            self._state = NavigationStatus.CANCELING
            self._publish_navigation_status()
            future = self._goal_handle.cancel_goal_async()
            future.add_done_callback(self._cancel_response)
        response.success = True
        response.message = "cancel requested"
        return response

    def _cancel_response(self, future) -> None:
        with self._lock:
            try:
                accepted = bool(future.result().goals_canceling)
            except Exception as exc:
                self._state = NavigationStatus.ACTIVE
                self._error = f"cancel request failed: {exc}"
                self._publish_navigation_status()
                return
            if not accepted:
                self._state = NavigationStatus.ACTIVE
                self._error = "Nav2 rejected the cancel request"
                self._publish_navigation_status()

    def _clear(self, _request: Trigger.Request, response: Trigger.Response) -> Trigger.Response:
        with self._lock:
            had_preview = self._preview is not None
            self._preview = None
            self._preview_deadline = None
            if not self._is_goal_active():
                self._state = NavigationStatus.IDLE
            self._error = ""
            self._delete_marker()
            self._publish_navigation_status()
        response.success = True
        response.message = "preview cleared" if had_preview else "no preview was set"
        return response

    def _is_goal_active(self) -> bool:
        return self._state in (NavigationStatus.ACCEPTING, NavigationStatus.ACTIVE,
                               NavigationStatus.CANCELING)

    def _finish(self, state: int, error: str) -> None:
        self._state = state
        self._error = error
        self._goal_handle = None
        self._remaining_distance = math.nan
        self._eta = math.nan
        self._publish_navigation_status()

    def _expire_preview(self) -> None:
        if self._preview is not None and self._preview_deadline is not None:
            if self._now_seconds() >= self._preview_deadline:
                self._preview = None
                self._preview_deadline = None
                if not self._is_goal_active():
                    self._state = NavigationStatus.IDLE
                self._error = "preview expired"
                self._delete_marker()

    def _tick(self) -> None:
        with self._lock:
            before = self._preview
            self._expire_preview()
            if before is not self._preview or self._preview is not None:
                self._publish_navigation_status()
            self._publish_system_status()

    def _publish_navigation_status(self) -> None:
        msg = NavigationStatus()
        msg.stamp = self.get_clock().now().to_msg()
        msg.state = self._state
        names = ["Idle", "Preview", "Submitting", "Navigating", "Canceling",
                 "Succeeded", "Canceled", "Failed"]
        msg.state_text = names[self._state] if self._state < len(names) else "Unknown"
        msg.preview_valid = self._preview is not None
        if self._preview is not None:
            msg.preview_goal = self._preview
            msg.preview_seconds_remaining = max(0.0, self._preview_deadline - self._now_seconds())
        msg.goal_active = self._is_goal_active()
        if self._goal is not None:
            msg.goal = self._goal
        msg.remaining_distance = self._remaining_distance
        msg.estimated_time_remaining = self._eta
        msg.error = self._error
        self._status_pub.publish(msg)

    def _publish_marker(self, pose: PoseStamped) -> None:
        marker = Marker()
        marker.header = pose.header
        marker.ns, marker.id, marker.type, marker.action = "goal_preview", 0, Marker.ARROW, Marker.ADD
        marker.pose = pose.pose
        marker.scale.x, marker.scale.y, marker.scale.z = 0.8, 0.16, 0.16
        marker.color.r, marker.color.g, marker.color.b, marker.color.a = 1.0, 0.65, 0.0, 0.95
        marker.lifetime = Duration(seconds=self._preview_timeout).to_msg()
        self._marker_pub.publish(marker)

    def _delete_marker(self) -> None:
        marker = Marker()
        marker.header.frame_id = self._map_frame
        marker.header.stamp = self.get_clock().now().to_msg()
        marker.ns, marker.id, marker.action = "goal_preview", 0, Marker.DELETE
        self._marker_pub.publish(marker)

    def _publish_description(self) -> None:
        description = str(self.get_parameter("robot_description").value)
        filename = str(self.get_parameter("robot_description_file").value)
        if not description and not filename:
            raise RuntimeError("robot_description_file is required and must point to a valid URDF")
        if not description:
            try:
                description = Path(filename).read_text(encoding="utf-8")
            except OSError as exc:
                raise RuntimeError(f"Cannot read robot_description_file: {exc}") from exc
        if "<robot" not in description:
            raise RuntimeError("robot_description_file does not contain a URDF <robot> element")
        if filename:
            try:
                description = rewrite_relative_assets(description)
            except (ValueError, ET.ParseError) as exc:
                raise RuntimeError(f"Cannot prepare URDF assets: {exc}") from exc
        msg = String(data=description)
        self._description_pub.publish(msg)

    def _start_health_check(self) -> None:
        with self._lock:
            if self._health_check_running:
                return
            self._health_check_running = True
        threading.Thread(target=self._health_check, daemon=True).start()

    def _health_check(self) -> None:
        online = False
        try:
            timeout = float(self.get_parameter("camera_health_timeout_sec").value)
            with urllib.request.urlopen(self.get_parameter("camera_health_url").value,
                                        timeout=timeout) as response:
                online = response.status == 200
        except (OSError, urllib.error.URLError, ValueError):
            pass
        with self._lock:
            self._camera_online = online
            self._health_check_running = False
            self._publish_system_status()

    def _publish_system_status(self) -> None:
        msg = SystemStatus()
        msg.stamp = self.get_clock().now().to_msg()
        msg.gateway_online = True
        msg.nav2_available = self._nav.server_is_ready()
        msg.camera_online = self._camera_online
        msg.camera_viewer_url = str(self.get_parameter("camera_viewer_url").value)
        unavailable = []
        if not msg.nav2_available:
            unavailable.append("Nav2 unavailable")
        if not msg.camera_online:
            unavailable.append("camera viewer offline")
        msg.detail = "; ".join(unavailable) or "all systems online"
        self._system_pub.publish(msg)

    def _publish_all(self) -> None:
        self._publish_navigation_status()
        self._publish_system_status()


def main(args=None) -> None:
    rclpy.init(args=args)
    node = DashboardGateway()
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
