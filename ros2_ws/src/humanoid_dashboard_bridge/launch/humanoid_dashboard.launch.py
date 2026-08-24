from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    arguments = [
        DeclareLaunchArgument("robot_description_file", default_value=""),
        DeclareLaunchArgument("camera_health_url", default_value="http://127.0.0.1:5000/healthz"),
        DeclareLaunchArgument("camera_viewer_url", default_value="http://127.0.0.1:5000/"),
        DeclareLaunchArgument("web_gateway_host", default_value="0.0.0.0"),
        DeclareLaunchArgument("web_gateway_port", default_value="8765"),
        DeclareLaunchArgument("asset_packages", default_value=""),
        DeclareLaunchArgument("enable_x2_hal", default_value="true"),
    ]
    gateway = Node(
        package="humanoid_dashboard_bridge",
        executable="gateway",
        name="humanoid_dashboard_gateway",
        output="screen",
        parameters=[{
            "robot_description_file": LaunchConfiguration("robot_description_file"),
            "camera_health_url": LaunchConfiguration("camera_health_url"),
            "camera_viewer_url": LaunchConfiguration("camera_viewer_url"),
        }],
    )
    web_gateway = Node(
        package="humanoid_dashboard_bridge",
        executable="web_gateway",
        name="humanoid_web_gateway",
        output="screen",
        parameters=[{
            "host": LaunchConfiguration("web_gateway_host"),
            "port": ParameterValue(LaunchConfiguration("web_gateway_port"), value_type=int),
            "asset_packages": LaunchConfiguration("asset_packages"),
            "robot_description_file": LaunchConfiguration("robot_description_file"),
            "enable_x2_hal": ParameterValue(LaunchConfiguration("enable_x2_hal"), value_type=bool),
        }],
    )
    return LaunchDescription(arguments + [gateway, web_gateway])
