"""The launch file builds its actions for both implementations, with and without a URDF."""

import pytest

pytest.importorskip("launch_ros")

from pathlib import Path  # noqa: E402

from launch import LaunchContext  # noqa: E402
from launch.launch_description_sources import PythonLaunchDescriptionSource  # noqa: E402
from launch_ros.actions import Node  # noqa: E402

LAUNCH = str(Path(__file__).resolve().parent.parent / "launch" / "imuninn.launch.py")


def _nodes(**args):
    context = LaunchContext()
    ld = PythonLaunchDescriptionSource(LAUNCH).get_launch_description(context)
    for k, v in args.items():
        context.launch_configurations[k] = v
    nodes = []
    for entity in ld.entities:
        described = entity.visit(context) or []
        nodes += [e for e in described if isinstance(e, Node)]
    return nodes


def _executables(nodes):
    return [n._Node__node_executable for n in nodes]


def _launch_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("imuninn_launch", LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_is_python_node():
    assert _executables(_nodes(host="10.0.0.2")) == ["imuninn_node_py"]


def test_cpp_node():
    assert _executables(_nodes(impl="cpp", host="10.0.0.2")) == ["imuninn_node"]


def test_bad_impl():
    with pytest.raises(RuntimeError):
        _nodes(impl="rust")


def test_phone_model_adds_robot_state_publisher():
    pytest.importorskip("imuninn")
    assert _executables(_nodes(host="10.0.0.2", phone_model="iPhone 17 Pro", frame_prefix="a/")) == \
        ["robot_state_publisher", "imuninn_node_py"]
    # an unknown model falls back to the node's own static frames
    assert _executables(_nodes(host="10.0.0.2", phone_model="Nokia 3310")) == ["imuninn_node_py"]


def test_urdf_from_the_python_on_path(monkeypatch):
    """`ros2 launch` may run on a Python without imuninn (virtual environment): ask python3 on PATH."""
    pytest.importorskip("imuninn")
    import shutil
    import subprocess
    import sys

    python = shutil.which("python3")
    if not python or subprocess.run([python, "-c", "import imuninn"], capture_output=True).returncode != 0:
        pytest.skip("python3 on PATH has no imuninn")
    urdf = _launch_module()._urdf
    expected = urdf("iPhone 17 Pro", "a/")
    assert "<robot" in expected and "a/device" in expected
    for name in [m for m in sys.modules if m == "imuninn" or m.startswith("imuninn.")]:
        monkeypatch.setitem(sys.modules, name, None)       # importing imuninn now fails in this process
    monkeypatch.setitem(sys.modules, "imuninn", None)
    assert urdf("iPhone 17 Pro", "a/") == expected
    with pytest.raises(RuntimeError):
        urdf("Nokia 3310", "")
    assert _executables(_nodes(host="10.0.0.2", phone_model="iPhone 17 Pro")) == ["robot_state_publisher", "imuninn_node_py"]
    assert _executables(_nodes(host="10.0.0.2", phone_model="Nokia 3310")) == ["imuninn_node_py"]
