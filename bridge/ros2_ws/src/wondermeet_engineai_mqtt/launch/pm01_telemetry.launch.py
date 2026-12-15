import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    default_params = os.path.join(
        get_package_share_directory('wondermeet_engineai_mqtt'),
        'config',
        'pm01_telemetry.yaml',
    )
    return LaunchDescription([
        DeclareLaunchArgument(
            'params_file',
            default_value=default_params,
            description='PM01 遥测桥参数文件（用户维护 device_number / mqtt_host）',
        ),
        Node(
            package='wondermeet_engineai_mqtt',
            executable='pm01_telemetry_node',
            name='pm01_telemetry_node',
            output='screen',
            parameters=[LaunchConfiguration('params_file')],
        ),
    ])
