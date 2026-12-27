from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def camera(context):
    package = "cxwl_depth_camera"
    config = LaunchConfiguration("params_file").perform(context)
    if not Path(config).is_file():
        raise RuntimeError(f"Camera parameter file not found: {config}")
    options = {}
    for name in ("device_id", "product_sn", "runtime", "registry", "depth_output", "mode",
                 "duration_s", "enable_imu", "synchronized", "rgb_hz", "color_max_fps", "imu_max_hz"):
        value = LaunchConfiguration(name).perform(context)
        if value:
            if name in ("mode", "duration_s", "rgb_hz", "color_max_fps", "imu_max_hz"):
                options[name] = int(value)
            elif name in ("enable_imu", "synchronized"):
                if value.lower() not in ("true", "false"):
                    raise ValueError(f"{name} must be true or false")
                options[name] = value.lower() == "true"
            else:
                options[name] = ParameterValue(value, value_type=str)
    return [Node(package=package, executable="camera_node", namespace=LaunchConfiguration("namespace"),
                 output="screen", parameters=[config, options])]


def generate_launch_description():
    config = Path(get_package_share_directory("cxwl_depth_camera")) / "config" / "camera.yaml"
    defaults = {"namespace": "camera", "params_file": str(config), "device_id": "", "product_sn": "",
                "runtime": "", "registry": "", "depth_output": "", "mode": "", "enable_imu": "",
                "duration_s": "", "synchronized": "", "rgb_hz": "", "color_max_fps": "", "imu_max_hz": ""}
    return LaunchDescription([
        *(DeclareLaunchArgument(name, default_value=value) for name, value in defaults.items()),
        OpaqueFunction(function=camera),
    ])
