"""Bridge one iMuninn phone to ROS 2.

    ros2 launch imuninn_ros imuninn.launch.py host:=10.0.0.23
    ros2 launch imuninn_ros imuninn.launch.py impl:=cpp host:=10.0.0.23 phone_model:="iPhone 17 Pro"

Two phones: launch twice with different ``namespace`` and ``frame_prefix`` values.
"""

import shutil
import subprocess

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, LogInfo, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

_URDF_SCRIPT = (
    "import sys\n"
    "from imuninn import hardware, models\n"
    "sys.stdout.write(models.to_urdf(hardware.get(sys.argv[1]), prefix=sys.argv[2]))\n"
)


def _urdf(model: str, prefix: str) -> str:
    """The phone's URDF from the iMuninn Python package (what `imuninn hardware export` writes)."""
    try:
        from imuninn import hardware, models
    except ImportError:
        # `ros2 launch` runs on the system Python; the package may be in an activated virtual
        # environment, so ask the python3 on PATH, the one the Python node runs with.
        python = shutil.which("python3")
        if not python:
            raise RuntimeError("the imuninn Python package is not installed") from None
        run = subprocess.run([python, "-c", _URDF_SCRIPT, model, prefix], capture_output=True, text=True, timeout=60)
        if run.returncode != 0:
            raise RuntimeError((run.stderr.strip().splitlines() or ["the imuninn Python package is not installed"])[-1]) from None
        return run.stdout
    return models.to_urdf(hardware.get(model), prefix=prefix)


def _setup(context):
    cfg = {k: LaunchConfiguration(k).perform(context) for k in
           ("namespace", "impl", "host", "port", "frame_prefix", "phone_model", "params_file")}
    if cfg["impl"] not in ("python", "cpp"):
        raise RuntimeError(f"impl must be 'python' or 'cpp', got '{cfg['impl']}'")
    actions = []

    # With phone_model set, the phone's URDF (the same file `imuninn hardware export` writes)
    # goes to robot_state_publisher: it publishes robot_description and the static camera / IMU
    # frames, so the node leaves static TF to it. Without it the node publishes those frames
    # itself, from the model the phone reports.
    urdf = None
    if cfg["phone_model"]:
        try:
            urdf = _urdf(cfg["phone_model"], cfg["frame_prefix"])
        except Exception as e:  # imuninn not installed, or unknown model
            actions.append(LogInfo(msg=f"[imuninn_ros] no URDF for '{cfg['phone_model']}' ({e}): "
                                       "the node publishes the static frames itself"))
    if urdf is not None:
        actions.append(Node(
            package="robot_state_publisher", executable="robot_state_publisher", namespace=cfg["namespace"],
            parameters=[{"robot_description": ParameterValue(urdf, value_type=str)}], output="screen"))

    params = {
        "host": ParameterValue(cfg["host"], value_type=str),
        "port": int(cfg["port"]),
        "frame_prefix": ParameterValue(cfg["frame_prefix"], value_type=str),
        "publish_static_tf": urdf is None,
    }
    if cfg["phone_model"]:
        params["model"] = ParameterValue(cfg["phone_model"], value_type=str)
    parameters = [params] + ([cfg["params_file"]] if cfg["params_file"] else [])
    actions.append(Node(
        package="imuninn_ros", executable="imuninn_node" if cfg["impl"] == "cpp" else "imuninn_node_py",
        name="imuninn", namespace=cfg["namespace"], parameters=parameters, output="screen"))
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("namespace", default_value="phone", description="Namespace of the topics and services; one per phone"),
        DeclareLaunchArgument("impl", default_value="python", description="Node implementation: python or cpp (same interface)"),
        DeclareLaunchArgument("host", default_value="", description="Phone address, host:port or (python) Bonjour device name; "
                                                                     "empty = first phone found (python only)"),
        DeclareLaunchArgument("port", default_value="7420", description="Control port when host has none"),
        DeclareLaunchArgument("frame_prefix", default_value="", description="Prefix of every TF frame, e.g. 'phone1/'"),
        DeclareLaunchArgument("phone_model", default_value="", description="e.g. 'iPhone 17 Pro': publish its URDF as "
                                                                            "robot_description and take the frames from it"),
        DeclareLaunchArgument("params_file", default_value="", description="YAML file with more node parameters"),
        OpaqueFunction(function=_setup),
    ])
