from __future__ import annotations

import time

import rclpy
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.duration import Duration
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node


class FakeNav2Server(Node):
    """Small acceptance-test action server; not installed as a production service."""

    def __init__(self) -> None:
        super().__init__("fake_nav2_server")
        self.declare_parameter("duration_sec", 2.0)
        self.declare_parameter("fail", False)
        self._server = ActionServer(
            self, NavigateToPose, "/navigate_to_pose", execute_callback=self.execute,
            goal_callback=lambda _goal: GoalResponse.ACCEPT,
            cancel_callback=lambda _goal: CancelResponse.ACCEPT,
        )

    def execute(self, handle):
        result = NavigateToPose.Result()
        duration = float(self.get_parameter("duration_sec").value)
        started = time.monotonic()
        while time.monotonic() - started < duration:
            if handle.is_cancel_requested:
                handle.canceled()
                return result
            elapsed = time.monotonic() - started
            feedback = NavigateToPose.Feedback()
            feedback.distance_remaining = max(0.0, duration - elapsed)
            feedback.estimated_time_remaining = Duration(seconds=max(0.0, duration - elapsed)).to_msg()
            handle.publish_feedback(feedback)
            time.sleep(0.1)
        if self.get_parameter("fail").value:
            handle.abort()
        else:
            handle.succeed()
        return result


def main(args=None) -> None:
    rclpy.init(args=args)
    node = FakeNav2Server()
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(node)
    try:
        executor.spin()
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown()
