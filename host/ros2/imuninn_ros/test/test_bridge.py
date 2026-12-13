"""End-to-end test: both nodes against a fake phone (fake_phone.py) on localhost.

The fake phone sends a deterministic sequence, so the test knows what every topic must carry
and checks that the C++ and the Python node publish the same interface with the same values:
topics, TF, camera info, depth, video (pass-through and decoded), battery, diagnostics,
services, phone parameters as ROS parameters, start-up values and reconnecting.

Run by `colcon test`; needs the iMuninn Python client (`pip install "imuninn[video]"`).
"""

from __future__ import annotations

import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus
from geometry_msgs.msg import PoseStamped
from rcl_interfaces.msg import Parameter as ParameterMsg
from rcl_interfaces.msg import ParameterEvent
from rcl_interfaces.srv import GetParameters, ListParameters, SetParameters
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import BatteryState, CameraInfo, CompressedImage, Image, Imu, MagneticField
from std_srvs.srv import Trigger
from tf2_msgs.msg import TFMessage

# The Python client is the one dependency rosdep does not install. Without it every test is
# collected and skipped with the reason below. (A module that skips itself at import leaves
# pytest with "no tests collected" and an error exit code, which colcon counts as a failure.)
try:
    import imuninn  # noqa: F401
    NO_CLIENT = ""
except ImportError as e:
    NO_CLIENT = (f"the iMuninn Python client cannot be imported by {sys.executable} ({e}): activate the "
                 'environment that has `pip install "imuninn[video]"` before `colcon test`')
pytestmark = pytest.mark.skipif(bool(NO_CLIENT), reason=NO_CLIENT)

if not NO_CLIENT:
    sys.path.insert(0, str(Path(__file__).parent))
    import fake_phone as fp
    from imuninn import frames as fr
    from imuninn.proto import imuninn_pb2 as pb

HERE = Path(__file__).resolve().parent
IMPLS = ("cpp", "py")


def _node_command(impl: str) -> list[str]:
    if impl == "cpp":
        exe = os.environ.get("IMUNINN_NODE_CPP")
        if not exe:
            from ament_index_python.packages import get_package_prefix
            exe = str(Path(get_package_prefix("imuninn_ros")) / "lib" / "imuninn_ros" / "imuninn_node")
        return [exe]
    return [sys.executable, "-c", "from imuninn_ros.node import main; main()"]


class Bridge:
    """The fake phone, the two nodes and a ROS node that records what they publish."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        os.environ["ROS_DOMAIN_ID"] = str(random.randint(120, 220))   # keep other ROS traffic out
        os.environ.setdefault("ROS_LOCALHOST_ONLY", "1")                  # Humble
        os.environ.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")  # Jazzy and later
        self.phone = fp.FakePhone().start_thread()
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(HERE.parent), env.get("PYTHONPATH", "")])
        self.procs = {}
        self.logs = {}
        for impl in IMPLS:
            args = ["--ros-args", "-r", f"__ns:=/{impl}", "-p", "host:=127.0.0.1", "-p", f"port:={self.phone.control_port}",
                    "-p", f"frame_prefix:={impl}/", "-p", "reconnect_period:=0.5", "-p", "watchdog_timeout:=1.0",
                    "-p", "time_sync_period:=3.0"]
            # start-up values: sent to the phone on connect; one with the wrong type each (ignored)
            if impl == "cpp":
                args += ["-p", "phone.imu.rate_hz:=50", "-p", "phone.rgb.zoom:=2"]
            else:
                args += ["-p", "phone.session.black_screen:=true", "-p", "phone.health.rate_hz:=1"]
            self.logs[impl] = open(tmp / f"{impl}.log", "w")
            self.procs[impl] = subprocess.Popen(_node_command(impl) + args, env=env, stdout=self.logs[impl],
                                                stderr=subprocess.STDOUT)
        rclpy.init()
        self.node = rclpy.create_node("imuninn_test")
        self.msgs: dict[str, list] = {}
        latched = QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.subs = []
        for impl in IMPLS:
            for topic, type_ in (("imu", Imu), ("mag", MagneticField), ("pose", PoseStamped), ("battery", BatteryState),
                                 ("camera_info", CameraInfo), ("image/h264", CompressedImage), ("image_raw", Image),
                                 ("depth/image_raw", Image), ("depth/confidence", Image), ("depth/camera_info", CameraInfo)):
                self._subscribe(f"/{impl}/{topic}", type_, 50)
        self._subscribe("/tf", TFMessage, 100)
        self._subscribe("/tf_static", TFMessage, latched)
        self._subscribe("/diagnostics", DiagnosticArray, 20)

    def _subscribe(self, topic: str, type_, qos) -> None:
        self.msgs[topic] = []
        self.subs.append(self.node.create_subscription(type_, topic, self.msgs[topic].append, qos))

    def spin(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            rclpy.spin_once(self.node, timeout_sec=0.02)

    def wait(self, condition, timeout: float = 20.0, what: str = "") -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            rclpy.spin_once(self.node, timeout_sec=0.02)
            if condition():
                return
        raise AssertionError(f"timed out waiting for {what or condition}\n{self.tail_logs()}")

    def log_text(self, impl: str) -> str:
        self.logs[impl].flush()
        return (self.tmp / f"{impl}.log").read_text()

    def tail_logs(self) -> str:
        out = []
        for impl in IMPLS:
            self.logs[impl].flush()
            out.append(f"--- {impl} node ---\n" + "\n".join((self.tmp / f"{impl}.log").read_text().splitlines()[-25:]))
        return "\n".join(out)

    def call(self, srv_type, name: str, request, timeout: float = 10.0):
        client = self.node.create_client(srv_type, name)
        assert client.wait_for_service(timeout_sec=timeout), f"service {name} not available\n{self.tail_logs()}"
        future = client.call_async(request)
        end = time.monotonic() + timeout
        while not future.done() and time.monotonic() < end:
            rclpy.spin_once(self.node, timeout_sec=0.02)
        assert future.done(), f"service {name} did not answer"
        self.node.destroy_client(client)
        return future.result()

    def get_param(self, impl: str, name: str):
        res = self.call(GetParameters, f"/{impl}/imuninn/get_parameters", GetParameters.Request(names=[name]))
        return Parameter.from_parameter_msg(ParameterMsg(name=name, value=res.values[0])).value

    def set_param(self, impl: str, name: str, value):
        req = SetParameters.Request(parameters=[Parameter(name, value=value).to_parameter_msg()])
        return self.call(SetParameters, f"/{impl}/imuninn/set_parameters", req).results[0]

    def list_params(self, impl: str) -> set[str]:
        res = self.call(ListParameters, f"/{impl}/imuninn/list_parameters", ListParameters.Request())
        return set(res.result.names)

    def phone_param(self, stream: str, key: str):
        sc = next(s for s in self.phone.config.streams if s.stream_id == stream)
        v = sc.params[key]
        return getattr(v, v.WhichOneof("v"))

    def close(self) -> None:
        for p in self.procs.values():
            p.send_signal(signal.SIGINT)
        for p in self.procs.values():
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        self.phone.stop_thread()
        self.node.destroy_node()
        rclpy.shutdown()
        for f in self.logs.values():
            f.close()


class ExtraNodes:
    """One more node of each kind in namespace /<impl>_<suffix>, with its own parameters."""

    def __init__(self, bridge: Bridge, suffix: str, params: list[str]):
        self.bridge, self.suffix = bridge, suffix
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(HERE.parent), env.get("PYTHONPATH", "")])
        self.procs = []
        for impl in IMPLS:
            log = open(bridge.tmp / f"{impl}_{suffix}.log", "w")
            args = ["--ros-args", "-r", f"__ns:=/{impl}_{suffix}", "-p", "host:=127.0.0.1", "-p", f"port:={bridge.phone.control_port}"]
            for p in params:
                args += ["-p", p]
            self.procs.append((subprocess.Popen(_node_command(impl) + args, env=env, stdout=log, stderr=subprocess.STDOUT), log))

    def status(self, impl: str):
        found = [s for m in self.bridge.msgs["/diagnostics"][-12:] for s in m.status
                 if s.name == f"/{impl}_{self.suffix}/imuninn: phone"]
        return found[-1] if found else None

    def value(self, impl: str, key: str) -> str:
        st = self.status(impl)
        return {v.key: v.value for v in st.values}.get(key, "") if st is not None else ""

    def close(self) -> None:
        for proc, _ in self.procs:
            proc.send_signal(signal.SIGINT)
        for proc, log in self.procs:
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            log.close()


@pytest.fixture(scope="module")
def bridge(tmp_path_factory):
    b = Bridge(tmp_path_factory.mktemp("imuninn_ros"))
    try:
        # both nodes connected, started the session and are streaming
        b.wait(lambda: all(len(b.msgs[f"/{i}/imu"]) > 20 and len(b.msgs[f"/{i}/pose"]) > 10 for i in IMPLS),
               timeout=40, what="imu and pose from both nodes")
        yield b
    finally:
        b.close()


def stamp(msg) -> float:
    return msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9


def pairs(a: list, b: list, tolerance: float = 0.004) -> list[tuple]:
    """Messages of the two nodes that carry the same phone sample (same stamp up to the two
    nodes' clock-offset estimates)."""
    out = []
    for m in a:
        n = min(b, key=lambda x: abs(stamp(x) - stamp(m)), default=None)
        if n is not None and abs(stamp(n) - stamp(m)) < tolerance:
            out.append((m, n))
    return out


def same_rotation(a, b, atol: float = 1e-9) -> bool:
    """Quaternions (x, y, z, w) of the same rotation: q and -q are equal."""
    a, b = np.asarray(a), np.asarray(b)
    return bool(np.allclose(a, b, atol=atol) or np.allclose(a, -b, atol=atol))


def test_connect_and_start(bridge):
    assert bridge.phone.actions.count(pb.SessionControl.ACTION_START) == 2    # auto_start, both nodes
    assert "audio" in bridge.phone.unsubscribed                                # no ROS message type for it


def test_imu(bridge):
    for impl in IMPLS:
        msgs = bridge.msgs[f"/{impl}/imu"]
        for m in msgs[:20]:
            i = round(m.angular_velocity.x)                  # the fake phone puts the sample number here
            assert m.header.frame_id == f"{impl}/imu"
            assert m.orientation_covariance[0] == -1.0
            # iOS sends the gravity sign; the bridge publishes specific force (REP 145)
            assert m.linear_acceleration.x == pytest.approx(-0.1 * np.sin(i), abs=1e-12)
            assert m.linear_acceleration.y == pytest.approx(-0.2)
            assert m.linear_acceleration.z == pytest.approx(9.80665)
            assert m.angular_velocity.y == pytest.approx(0.01 * i)
            assert m.angular_velocity.z == pytest.approx(-0.5)
        mag = bridge.msgs[f"/{impl}/mag"][0]
        assert mag.magnetic_field.x == pytest.approx(20e-6) and mag.magnetic_field.y == pytest.approx(-5e-6)
        # stamps: device time moved onto this machine's clock
        assert abs(stamp(msgs[-1]) - time.time()) < 5.0


def test_pose_and_tf(bridge):
    conv = fr.FrameConverter(model=fp.MODEL, platform=pb.PLATFORM_IOS)
    expected = [fr.pos_quat_from_tf(conv.pose(fp.pose_sample(i, 0).pose).world_tf_device) for i in range(4000)]
    for impl in IMPLS:
        msgs = bridge.msgs[f"/{impl}/pose"]
        assert msgs[0].header.frame_id == f"{impl}/world"
        for m in msgs[:15]:
            p = np.array([m.pose.position.x, m.pose.position.y, m.pose.position.z])
            q = np.array([m.pose.orientation.x, m.pose.orientation.y, m.pose.orientation.z, m.pose.orientation.w])
            pos, quat = min(expected, key=lambda e: np.linalg.norm(e[0] - p))
            assert np.allclose(p, pos, atol=1e-9)
            assert same_rotation(q, quat)
        tfs = [t for m in bridge.msgs["/tf"] for t in m.transforms if t.child_frame_id == f"{impl}/device"]
        assert tfs and tfs[0].header.frame_id == f"{impl}/world"
        match = [m for m in msgs if stamp(m) == stamp(tfs[-1])]
        assert match and match[0].pose.position.x == tfs[-1].transform.translation.x
    both = pairs(bridge.msgs["/cpp/pose"], bridge.msgs["/py/pose"])
    assert len(both) > 5
    for c, p in both:
        assert c.pose.position.x == pytest.approx(p.pose.position.x, abs=1e-9)
        assert c.pose.orientation.w == pytest.approx(p.pose.orientation.w, abs=1e-9)


def test_static_tf(bridge):
    bridge.wait(lambda: len({t.child_frame_id for m in bridge.msgs["/tf_static"] for t in m.transforms}) >= 12,
                what="static frames of both nodes")
    frames = {}
    for m in bridge.msgs["/tf_static"]:
        for t in m.transforms:
            impl, name = t.child_frame_id.split("/", 1)
            assert t.header.frame_id == f"{impl}/device"
            tr, ro = t.transform.translation, t.transform.rotation
            frames.setdefault(impl, {})[name] = np.array([tr.x, tr.y, tr.z, ro.x, ro.y, ro.z, ro.w])
    assert set(frames["cpp"]) == set(frames["py"]) == {"imu", "magsafe", "cam_main_optical", "cam_ultra_wide_optical",
                                                       "cam_telephoto_optical", "cam_front_optical"}
    for name, value in frames["cpp"].items():
        assert np.allclose(value[:3], frames["py"][name][:3], atol=1e-9), name
        assert same_rotation(value[3:], frames["py"][name][3:]), name
    from imuninn import hardware
    main = hardware.get(fp.MODEL).device_tf("cam_main_optical")
    assert np.allclose(frames["cpp"]["cam_main_optical"][:3], main[:3, 3], atol=1e-9)
    assert same_rotation(frames["cpp"]["cam_main_optical"][3:], fr.rot_to_quat(main[:3, :3]))
    assert np.allclose(frames["cpp"]["imu"], [0, 0, 0, 0, 0, 0, 1])


def test_camera_info(bridge):
    for impl in IMPLS:
        for topic, w, h in (("camera_info", fp.VIDEO_W, fp.VIDEO_H), ("depth/camera_info", fp.DEPTH_W, fp.DEPTH_H)):
            bridge.wait(lambda: bridge.msgs[f"/{impl}/{topic}"], what=f"{impl} {topic}")
            ci = bridge.msgs[f"/{impl}/{topic}"][-1]
            assert (ci.width, ci.height) == (w, h)
            assert ci.header.frame_id == f"{impl}/cam_main_optical"
            assert ci.distortion_model == "plumb_bob" and list(ci.d) == [0.0] * 5
            assert list(ci.k) == pytest.approx([0.9 * w, 0, w / 2 - 0.5, 0, 0.91 * w, h / 2 + 0.25, 0, 0, 1])
            assert list(ci.p) == pytest.approx([0.9 * w, 0, w / 2 - 0.5, 0, 0, 0.91 * w, h / 2 + 0.25, 0, 0, 0, 1, 0])


def test_depth(bridge):
    for impl in IMPLS:
        bridge.wait(lambda: len(bridge.msgs[f"/{impl}/depth/image_raw"]) > 3 and len(bridge.msgs[f"/{impl}/depth/confidence"]) > 3,
                    what=f"{impl} depth")
        for m in bridge.msgs[f"/{impl}/depth/image_raw"][-3:]:
            assert (m.width, m.height, m.encoding, m.step, m.is_bigendian) == (fp.DEPTH_W, fp.DEPTH_H, "16UC1", fp.DEPTH_W * 2, 0)
            assert m.header.frame_id == f"{impl}/cam_main_optical"
            data = bytes(m.data)
            assert data == fp.depth_image(fp.depth_index(data))[0]
        m = bridge.msgs[f"/{impl}/depth/confidence"][-1]
        assert (m.width, m.height, m.encoding, m.step) == (fp.DEPTH_W, fp.DEPTH_H, "mono8", fp.DEPTH_W)
        assert set(bytes(m.data)) == {0, 1, 2}
        # depth and its confidence plane come from the same frame
        d = [x for x in bridge.msgs[f"/{impl}/depth/image_raw"] if stamp(x) == stamp(m)]
        assert d and bytes(m.data) == fp.depth_image(fp.depth_index(bytes(d[0].data)))[1]


def test_video(bridge):
    units = fp.h264_access_units()
    for impl in IMPLS:
        bridge.wait(lambda: len(bridge.msgs[f"/{impl}/image/h264"]) > 12 and len(bridge.msgs[f"/{impl}/image_raw"]) > 6,
                    what=f"{impl} video")
        for m in bridge.msgs[f"/{impl}/image/h264"][-12:]:
            assert m.format == "h264" and bytes(m.data) in units          # the phone's bytes, untouched
            assert m.header.frame_id == f"{impl}/cam_main_optical"
        m = bridge.msgs[f"/{impl}/image_raw"][-1]
        assert (m.width, m.height, m.encoding, m.step) == (fp.VIDEO_W, fp.VIDEO_H, "rgb8", fp.VIDEO_W * 3)
        img = np.frombuffer(bytes(m.data), np.uint8).reshape(fp.VIDEO_H, fp.VIDEO_W, 3)
        assert img.std() > 20                                             # a picture, not a blank frame
        # image, packet and camera info of one frame share the stamp
        assert any(stamp(x) == stamp(m) for x in bridge.msgs[f"/{impl}/image/h264"])
        assert any(stamp(x) == stamp(m) for x in bridge.msgs[f"/{impl}/camera_info"])
    both = pairs(bridge.msgs["/cpp/image_raw"], bridge.msgs["/py/image_raw"])
    assert len(both) > 3
    for c, p in both:   # same decoder family; only the colour conversion may round differently
        a = np.frombuffer(bytes(c.data), np.uint8).astype(int)
        b = np.frombuffer(bytes(p.data), np.uint8).astype(int)
        assert np.abs(a - b).mean() < 4.0


def test_late_image_subscriber_gets_a_keyframe(bridge):
    """image_raw is decoded only while subscribed; a new subscriber makes the node ask the phone
    for a keyframe (by subscribing to the stream again) so decoding starts at once."""
    raw_subs = [s for s in bridge.subs if s.topic_name.endswith("/image_raw") and "depth" not in s.topic_name]
    assert len(raw_subs) == 2
    for s in raw_subs:
        bridge.subs.remove(s)
        bridge.node.destroy_subscription(s)
    bridge.spin(1.0)                       # the nodes notice and stop decoding
    bridge.phone.hold_keyframes = True     # from here the phone sends a keyframe only when asked for one
    bridge.spin(0.5)                       # keyframes already on their way have passed
    before = len(bridge.phone.subscribed)
    try:
        for impl in IMPLS:
            bridge.msgs[f"/{impl}/image_raw"].clear()
            bridge._subscribe(f"/{impl}/image_raw", Image, 50)
        # Without a keyframe nothing can be decoded, so pictures arriving means a node asked.
        bridge.wait(lambda: all(len(bridge.msgs[f"/{i}/image_raw"]) > 2 for i in IMPLS), what="image_raw again")
    finally:
        bridge.phone.hold_keyframes = False
    assert bridge.phone.subscribed[before:].count(["rgb"]) >= 1


def test_battery_and_diagnostics(bridge):
    for impl in IMPLS:
        bridge.wait(lambda: bridge.msgs[f"/{impl}/battery"], what=f"{impl} battery")
        b = bridge.msgs[f"/{impl}/battery"][-1]
        assert b.percentage == pytest.approx(0.75)
        assert b.power_supply_status == BatteryState.POWER_SUPPLY_STATUS_CHARGING
        assert b.present and np.isnan(b.voltage)

        def status():
            found = [s for m in bridge.msgs["/diagnostics"] for s in m.status if s.name == f"/{impl}/imuninn: phone"]
            return found[-1] if found else None
        bridge.wait(lambda: status() is not None and status().level == DiagnosticStatus.OK and
                    any(v.key == "thermal" for v in status().values), what=f"{impl} diagnostics")
        values = {v.key: v.value for v in status().values}
        assert status().hardware_id == "fake-0001"
        assert values["connected"] == "true" and values["model"] == fp.MODEL
        assert values["thermal"] == "fair" and values["tracking"] == "normal"
        assert int(values["imu.received"]) > 20 and values["imu.dropped"] == "0"
    keys = []
    for impl in IMPLS:
        st = [s for m in bridge.msgs["/diagnostics"] for s in m.status if s.name == f"/{impl}/imuninn: phone" and
              any(v.key == "thermal" for v in s.values)][-1]
        keys.append({v.key for v in st.values})
    assert keys[0] == keys[1]


def test_services(bridge):
    for impl in IMPLS:
        n = len(bridge.phone.actions)
        for name, action in (("stop", pb.SessionControl.ACTION_STOP), ("start", pb.SessionControl.ACTION_START),
                             ("start_recording", pb.SessionControl.ACTION_START_RECORDING),
                             ("stop_recording", pb.SessionControl.ACTION_STOP_RECORDING)):
            res = bridge.call(Trigger, f"/{impl}/{name}", Trigger.Request())
            assert res.success, res.message
            bridge.wait(lambda: bridge.phone.actions[n:] and bridge.phone.actions[-1] == action, timeout=5, what=name)
        res = bridge.call(Trigger, f"/{impl}/time_sync", Trigger.Request())
        assert res.success and res.message.startswith("clock offset")


def test_parameters(bridge):
    names = {impl: {n for n in bridge.list_params(impl) if n.startswith("phone.")} for impl in IMPLS}
    assert names["cpp"] == names["py"]
    assert {"phone.session.mode", "phone.session.black_screen", "phone.imu.enabled", "phone.imu.rate_hz",
            "phone.rgb.exposure_mode", "phone.rgb.zoom", "phone.rgb.lens_count", "phone.audio.enabled"} <= names["cpp"]
    own = {impl: {n for n in bridge.list_params(impl) if not n.startswith("phone.")} for impl in IMPLS}
    ignore = {"use_sim_time", "start_type_description_service"}
    assert {n for n in own["cpp"] if not n.startswith("qos_overrides")} - ignore == \
           {n for n in own["py"] if not n.startswith("qos_overrides")} - ignore

    # the start-up values given to the nodes reached the phone, and the other node saw the change
    assert bridge.phone_param("imu", "rate_hz") == 50
    assert bridge.phone.config.session_params["black_screen"].b is True
    bridge.wait(lambda: bridge.get_param("cpp", "phone.session.black_screen") is True, timeout=5, what="cpp sees black_screen")
    # ... except the two of the wrong type (an integer for a float parameter)
    assert bridge.phone_param("rgb", "zoom") == 1.0 and bridge.phone_param("health", "rate_hz") == 2.0
    assert bridge.get_param("cpp", "phone.rgb.zoom") == 1.0 and bridge.get_param("py", "phone.health.rate_hz") == 2.0
    logs = bridge.tail_logs()
    assert "start-up value for phone.rgb.zoom ignored" in logs and "start-up value for phone.health.rate_hz ignored" in logs
    bridge.wait(lambda: bridge.get_param("py", "phone.imu.rate_hz") == 50, timeout=5, what="py sees rate_hz")
    assert bridge.get_param("cpp", "phone.imu.rate_hz") == 50
    assert bridge.get_param("cpp", "phone.rgb.exposure_mode") == "auto"
    assert bridge.get_param("py", "phone.audio.enabled") is False

    for impl, other in (("cpp", "py"), ("py", "cpp")):
        zoom = 3.0 if impl == "cpp" else 4.5
        assert bridge.set_param(impl, "phone.rgb.zoom", zoom).successful
        assert bridge.phone_param("rgb", "zoom") == zoom
        bridge.wait(lambda: bridge.get_param(other, "phone.rgb.zoom") == zoom, timeout=5, what="other node follows")
        # out of range: the phone clamps, the node says so in its log and the ROS parameter follows the phone
        assert bridge.set_param(impl, "phone.rgb.zoom", 50.0).successful
        bridge.wait(lambda: "phone.rgb.zoom: the phone set 10" in bridge.log_text(impl), timeout=5, what="clamp in the log")
        assert "(asked for 50" in bridge.log_text(impl)
        bridge.wait(lambda: bridge.get_param(impl, "phone.rgb.zoom") == 10.0, timeout=5, what="clamped value")
        # refused by the phone: the ROS parameter keeps its value
        r = bridge.set_param(impl, "phone.rgb.exposure_mode", "bogus")
        assert not r.successful and "rejected" in r.reason
        assert bridge.get_param(impl, "phone.rgb.exposure_mode") == "auto"
        r = bridge.set_param(impl, "phone.rgb.lens_count", 5)
        assert not r.successful and "read-only" in r.reason
        mode = "camera" if impl == "cpp" else "ar"
        assert bridge.set_param(impl, "phone.session.mode", mode).successful
        assert bridge.phone.config.mode == (pb.SESSION_MODE_CAMERA if mode == "camera" else pb.SESSION_MODE_AR)
        bridge.wait(lambda: bridge.get_param(other, "phone.session.mode") == mode, timeout=5, what="mode follows")
        # not a mode the phone has: refused with the reason, and the phone keeps its mode
        r = bridge.set_param(impl, "phone.session.mode", "Camera")
        assert not r.successful and '"ar" or "camera"' in r.reason, r.reason
        assert bridge.phone.config.mode == (pb.SESSION_MODE_CAMERA if mode == "camera" else pb.SESSION_MODE_AR)
        assert bridge.get_param(impl, "phone.session.mode") == mode
        assert bridge.set_param(impl, "phone.depth.enabled", False).successful
        assert not next(s for s in bridge.phone.config.streams if s.stream_id == "depth").enabled
        assert bridge.set_param(impl, "phone.depth.enabled", True).successful
        # the phone's settings moved on without this node hearing of it: the set still goes through
        bridge.phone.config.config_version += 5
        assert bridge.set_param(impl, "phone.imu.rate_hz", 80 if impl == "cpp" else 90).successful
        assert bridge.phone_param("imu", "rate_hz") == (80 if impl == "cpp" else 90)

    # one writer at a time: the node that set something first holds the lease, the other is refused
    bridge.phone.lease_enabled = True
    try:
        assert bridge.set_param("cpp", "phone.rgb.zoom", 2.0).successful
        r = bridge.set_param("py", "phone.rgb.zoom", 6.0)
        assert not r.successful and "lease" in r.reason
        assert bridge.phone_param("rgb", "zoom") == 2.0
        bridge.phone.writer = None
        assert bridge.set_param("py", "phone.rgb.zoom", 6.0).successful
        r = bridge.set_param("cpp", "phone.rgb.zoom", 2.0)
        assert not r.successful and "lease" in r.reason
    finally:
        bridge.phone.lease_enabled = False
        bridge.phone.writer = None


def test_parameter_waits_for_the_phone(bridge):
    """The phone answers a change at once, then applies it, and only then announces its new
    configuration. Until the announcement the ROS parameter shows what the phone confirmed in its
    answer (the clamped value, if it clamped), not the phone's previous configuration."""
    phone = bridge.phone
    phone.config_changed_delay = 1.0
    try:
        for impl in IMPLS:
            old = bridge.get_param(impl, "phone.session.mode")
            new = "camera" if old == "ar" else "ar"
            assert bridge.set_param(impl, "phone.session.mode", new).successful
            # a second parameter right behind it: the announcement of the first does not have it yet
            assert bridge.set_param(impl, "phone.imu.rate_hz", 60).successful
            end = time.monotonic() + 1.6
            while time.monotonic() < end:
                assert bridge.get_param(impl, "phone.session.mode") == new
                assert bridge.get_param(impl, "phone.imu.rate_hz") == 60
                bridge.spin(0.1)
            assert bridge.set_param(impl, "phone.session.mode", old).successful
            bridge.spin(1.3)     # both announcements are out before the other node takes its turn
            assert bridge.get_param(impl, "phone.session.mode") == old
        # the clamped value comes with the answer: it shows although nothing is announced
        phone.config_changed_delay = 0.0
        phone.announce_config = False
        for impl in IMPLS:
            assert bridge.set_param(impl, "phone.rgb.zoom", 50.0).successful     # the phone clamps to 10
            bridge.wait(lambda: bridge.get_param(impl, "phone.rgb.zoom") == 10.0, timeout=2, what="clamped value from the answer")
    finally:
        phone.config_changed_delay = 0.0
        phone.announce_config = True
    # an announced change again, so that both nodes are level with the phone for the tests that follow
    assert bridge.set_param("cpp", "phone.rgb.zoom", 2.0).successful
    bridge.wait(lambda: all(bridge.get_param(i, "phone.rgb.zoom") == 2.0 for i in IMPLS), timeout=5, what="both nodes follow")


def test_parameter_while_the_phone_is_busy(bridge):
    """An iPhone that switches to camera mode restarts its capture session before it announces the
    change: about nine seconds in which it answers no request. For all of that time the parameter
    reads the new mode and the node answers parameter requests without delay."""
    phone = bridge.phone
    busy = 9.0
    if "/parameter_events" not in bridge.msgs:
        bridge._subscribe("/parameter_events", ParameterEvent, 100)
        bridge.spin(1.0)     # found by both nodes before the first change
    events = bridge.msgs["/parameter_events"]
    for impl in IMPLS:
        old = bridge.get_param(impl, "phone.session.mode")
        new = "camera" if old == "ar" else "ar"
        events.clear()
        phone.config_changed_delay, phone.busy_while_applying = busy, True
        try:
            t0 = time.monotonic()
            assert bridge.set_param(impl, "phone.session.mode", new).successful
            slowest = 0.0
            while time.monotonic() - t0 < busy - 0.5:
                t = time.monotonic()
                assert bridge.get_param(impl, "phone.session.mode") == new, f"{impl} after {t - t0:.1f} s"
                slowest = max(slowest, time.monotonic() - t)
                bridge.spin(0.25)
            assert slowest < 1.0, f"{impl}: a parameter request took {slowest:.1f} s while the phone was busy"
            bridge.spin(1.5)     # the announcement is out
            assert bridge.get_param(impl, "phone.session.mode") == new
        finally:
            phone.config_changed_delay, phone.busy_while_applying = 0.0, False
        # the mode changed once in this node's parameters: no step back to the old value in between
        changes = [p.value.string_value for e in events if e.node == f"/{impl}/imuninn"
                   for p in e.changed_parameters if p.name == "phone.session.mode"]
        assert changes == [new], changes
        assert bridge.set_param(impl, "phone.session.mode", old).successful
        bridge.wait(lambda: all(bridge.get_param(i, "phone.session.mode") == old for i in IMPLS), timeout=5, what="mode back")


def test_clock_is_measured_again(bridge):
    """The clocks of phone and PC drift apart, so the offset is measured again and again
    (every 3 s in this test, every 60 s by default), also with the session stopped."""
    before = bridge.phone.time_sync_count
    bridge.spin(7.5)
    # two nodes, at least two rounds each, eight pings a round
    assert bridge.phone.time_sync_count - before >= 2 * 2 * 8


def test_hevc(bridge):
    """The phone sends H.264 today; HEVC is in the protocol. It goes out on image/h265 (created
    on the first HEVC frame) and image_raw keeps working."""
    bridge.phone.video_codec = "hevc"
    try:
        for impl in IMPLS:
            bridge._subscribe(f"/{impl}/image/h265", CompressedImage, 50)
            bridge.msgs[f"/{impl}/image_raw"].clear()
        bridge.wait(lambda: all(len(bridge.msgs[f"/{i}/image/h265"]) > 6 and len(bridge.msgs[f"/{i}/image_raw"]) > 3 for i in IMPLS),
                    what="HEVC packets and decoded images")
        units = fp.access_units("hevc")
        for impl in IMPLS:
            m = bridge.msgs[f"/{impl}/image/h265"][-1]
            assert m.format == "h265" and bytes(m.data) in units
            raw = bridge.msgs[f"/{impl}/image_raw"][-1]
            assert (raw.width, raw.height, raw.encoding) == (fp.VIDEO_W, fp.VIDEO_H, "rgb8")
            assert np.frombuffer(bytes(raw.data), np.uint8).std() > 20
    finally:
        bridge.phone.video_codec = "h264"
        for impl in IMPLS:
            bridge.msgs[f"/{impl}/image_raw"].clear()
    bridge.wait(lambda: all(len(bridge.msgs[f"/{i}/image_raw"]) > 3 for i in IMPLS), what="H.264 again")


def test_stamps_stay_on_this_clock(bridge):
    """Stamps are the phone's sample times moved onto this machine's clock. Well into the session
    they must still be "now": a stamp that runs ahead or falls behind would show here."""
    topics = ("imu", "pose", "image/h264", "depth/image_raw")
    counts = {(impl, t): len(bridge.msgs[f"/{impl}/{t}"]) for impl in IMPLS for t in topics}
    bridge.wait(lambda: all(len(bridge.msgs[f"/{impl}/{t}"]) > n + 2 for (impl, t), n in counts.items()),
                what="fresh messages on every topic")
    now = time.time()
    for impl in IMPLS:
        for t in topics:
            assert abs(stamp(bridge.msgs[f"/{impl}/{t}"][-1]) - now) < 2.0, (impl, t)


def test_newer_phone(bridge):
    """A phone with a later protocol version sends control messages and data bodies this schema
    does not have. Both are ignored: the nodes stay connected and keep publishing."""
    bridge.phone.newer = True
    try:
        for impl in IMPLS:
            assert bridge.call(Trigger, f"/{impl}/stop", Trigger.Request()).success
        for impl in IMPLS:
            assert bridge.call(Trigger, f"/{impl}/start", Trigger.Request()).success
        sent = bridge.phone.newer_sent
        counts = {impl: len(bridge.msgs[f"/{impl}/imu"]) for impl in IMPLS}
        bridge.wait(lambda: bridge.phone.newer_sent > sent + 20
                    and all(len(bridge.msgs[f"/{i}/imu"]) > counts[i] + 50 for i in IMPLS), what="data next to unknown messages")
        assert all(p.poll() is None for p in bridge.procs.values()), bridge.tail_logs()
        assert len(bridge.phone.clients) == len(IMPLS)
    finally:
        bridge.phone.newer = False


def test_quiet_link_is_probed(bridge):
    """A stopped session sends nothing. The nodes then ask the phone for its config instead of
    assuming the link is dead, and stay connected."""
    for impl in IMPLS:
        assert bridge.call(Trigger, f"/{impl}/stop", Trigger.Request()).success
    before = bridge.phone.get_config_count
    bridge.spin(3.5)
    assert bridge.phone.get_config_count - before >= 4          # both nodes, about once a second
    for impl in IMPLS:
        st = [s for m in bridge.msgs["/diagnostics"][-4:] for s in m.status if s.name == f"/{impl}/imuninn: phone"][-1]
        assert {v.key: v.value for v in st.values}["connected"] == "true"
        assert st.level == DiagnosticStatus.OK, st.message
        assert "lost" not in bridge.tail_logs()
        assert bridge.call(Trigger, f"/{impl}/start", Trigger.Request()).success


def test_dead_link_reconnects(bridge):
    """Wi-Fi drops: the sockets stay open but nothing arrives and nothing is answered. The nodes
    notice, report it and connect again once the phone is back."""
    def level(impl):
        found = [s for m in bridge.msgs["/diagnostics"][-6:] for s in m.status if s.name == f"/{impl}/imuninn: phone"]
        return found[-1].level if found else None
    bridge.phone.mute = True
    bridge.wait(lambda: all(level(i) == DiagnosticStatus.ERROR for i in IMPLS), timeout=30, what="both nodes notice the dead link")
    bridge.phone.mute = False
    for topic in bridge.msgs:
        if topic != "/tf_static":
            bridge.msgs[topic].clear()
    bridge.wait(lambda: all(len(bridge.msgs[f"/{i}/imu"]) > 10 for i in IMPLS), timeout=40, what="data after the link is back")
    bridge.wait(lambda: all(level(i) == DiagnosticStatus.OK for i in IMPLS), timeout=10, what="diagnostics OK again")


def test_reconnect(bridge):
    port = bridge.phone.control_port
    bridge.phone.stop_thread()

    def level(impl):
        found = [s for m in bridge.msgs["/diagnostics"][-6:] for s in m.status if s.name == f"/{impl}/imuninn: phone"]
        return found[-1].level if found else None
    bridge.wait(lambda: all(level(i) == DiagnosticStatus.ERROR for i in IMPLS), timeout=30, what="both nodes report the loss")
    bridge.phone = fp.FakePhone(port).start_thread()
    for topic in bridge.msgs:
        bridge.msgs[topic].clear()
    bridge.wait(lambda: all(len(bridge.msgs[f"/{i}/imu"]) > 10 and len(bridge.msgs[f"/{i}/depth/image_raw"]) > 2 and
                            len(bridge.msgs[f"/{i}/image_raw"]) > 2 for i in IMPLS), timeout=40, what="data after reconnecting")
    bridge.wait(lambda: all(level(i) == DiagnosticStatus.OK for i in IMPLS), timeout=10, what="diagnostics OK again")
    # the new phone has default settings again: the parameters follow it
    for impl in IMPLS:
        bridge.wait(lambda: bridge.get_param(impl, "phone.rgb.zoom") == 1.0, timeout=5, what="parameters re-read")


def test_stalled_link_is_reported(bridge):
    """Wi-Fi drops for a few seconds and is back before the watchdog acts. While nothing arrives the
    diagnostics say so. A stopped session is not a stall: the phone keeps reporting its health."""
    def level(impl):
        found = [s for m in bridge.msgs["/diagnostics"][-6:] for s in m.status if s.name == f"/{impl}/imuninn: phone"]
        return found[-1].level if found else None
    extra = ExtraNodes(bridge, "stall", ["watchdog_timeout:=60.0"])
    try:
        def flowing():
            return all(extra.status(i) is not None and extra.status(i).level == DiagnosticStatus.OK and
                       float(extra.value(i, "last_data_age_s") or 9) < 0.5 and
                       int(extra.value(i, "imu.received") or 0) > 20 for i in IMPLS)
        bridge.wait(flowing, timeout=30, what="the extra nodes receive data")

        bridge.phone.idle_health = True
        # (any client's STOP stops the phone's session for all of them)
        assert bridge.call(Trigger, f"/{IMPLS[0]}/stop", Trigger.Request()).success
        bridge.wait(lambda: not bridge.phone.started.is_set(), timeout=5, what="session stopped")
        end = time.monotonic() + 4.0
        while time.monotonic() < end:
            bridge.spin(0.2)
            for impl in IMPLS:
                assert extra.status(impl).level == DiagnosticStatus.OK, extra.status(impl).message
        assert bridge.call(Trigger, f"/{IMPLS[0]}/start", Trigger.Request()).success
        bridge.spin(1.5)
        bridge.wait(flowing, timeout=10, what="data after the session started again")

        bridge.phone.mute = True
        bridge.wait(lambda: all(extra.status(i).level == DiagnosticStatus.WARN and
                                extra.status(i).message.startswith("no data for ") for i in IMPLS),
                    timeout=15, what="both nodes report the silence")
        bridge.phone.mute = False
        bridge.wait(flowing, timeout=15, what="diagnostics OK once data is back")
    finally:
        bridge.phone.mute = False
        bridge.phone.idle_health = False
        extra.close()
    # (the two main nodes have a 1 s watchdog and may have connected again meanwhile)
    for topic in bridge.msgs:
        if topic != "/tf_static":
            bridge.msgs[topic].clear()
    bridge.wait(lambda: all(len(bridge.msgs[f"/{i}/imu"]) > 10 for i in IMPLS), timeout=40, what="data in the main nodes")
    bridge.wait(lambda: all(level(i) == DiagnosticStatus.OK for i in IMPLS), timeout=10, what="diagnostics OK again")


def test_blocked_udp_is_reported(bridge):
    """A firewall on the PC drops what the phone sends over UDP: video and depth arrive, IMU, pose
    and health do not. The nodes say so, and what to change."""
    def status(impl):
        found = [s for m in bridge.msgs["/diagnostics"][-6:] for s in m.status if s.name == f"/{impl}/imuninn: phone"]
        return found[-1] if found else None
    hint = "allow incoming UDP from the phone in this computer's firewall"
    port = bridge.phone.control_port
    bridge.phone.stop_thread()
    phone = fp.FakePhone(port)
    phone.no_udp = True
    bridge.phone = phone.start_thread()
    bridge.wait(lambda: all(status(i) is not None and status(i).level == DiagnosticStatus.WARN and
                            "UDP" in status(i).message for i in IMPLS), timeout=40, what="both nodes report the missing UDP data")
    for topic in bridge.msgs:
        bridge.msgs[topic].clear()
    bridge.spin(1.0)
    for impl in IMPLS:
        assert bridge.log_text(impl).count(hint) == 1, bridge.tail_logs()
        assert "while video or depth arrives" in bridge.log_text(impl)
        assert len(bridge.msgs[f"/{impl}/depth/image_raw"]) > 2 and not bridge.msgs[f"/{impl}/imu"]
    bridge.phone.no_udp = False
    bridge.wait(lambda: all(status(i).level == DiagnosticStatus.OK and len(bridge.msgs[f"/{i}/imu"]) > 10 for i in IMPLS),
                timeout=10, what="diagnostics OK once UDP arrives")
    for impl in IMPLS:
        assert "IMU, pose and health data arrive now" in bridge.log_text(impl)


def test_missing_pose_is_reported(bridge):
    """An Android phone sends no pose while its AR tracking is limited, and everything else goes on.
    pose and /tf stop, and the nodes say why."""
    def status(impl):
        found = [s for m in bridge.msgs["/diagnostics"][-6:] for s in m.status if s.name == f"/{impl}/imuninn: phone"]
        return found[-1] if found else None

    def tracking(impl):
        return {v.key: v.value for v in status(impl).values}.get("tracking")
    bridge.wait(lambda: all(status(i) is not None and status(i).level == DiagnosticStatus.OK and
                            tracking(i) == "normal" for i in IMPLS), timeout=40, what="both nodes get poses")
    dropped = {i: {v.key: v.value for v in status(i).values}["ar_pose.dropped"] for i in IMPLS}
    bridge.phone.no_pose = True
    try:
        bridge.wait(lambda: all(status(i).level == DiagnosticStatus.WARN and "no pose" in status(i).message and
                                tracking(i) == "no_pose" for i in IMPLS), timeout=10, what="both nodes report the missing pose")
        for topic in bridge.msgs:
            if topic != "/tf_static":
                bridge.msgs[topic].clear()
        bridge.spin(1.0)
        for impl in IMPLS:
            assert not bridge.msgs[f"/{impl}/pose"]
            assert not [t for m in bridge.msgs["/tf"] for t in m.transforms if t.child_frame_id == f"{impl}/device"]
            assert len(bridge.msgs[f"/{impl}/imu"]) > 10
            assert bridge.log_text(impl).count("its AR tracking is limited") == 1, bridge.tail_logs()
    finally:
        bridge.phone.no_pose = False
    bridge.wait(lambda: all(status(i).level == DiagnosticStatus.OK and tracking(i) == "normal" and
                            bridge.msgs[f"/{i}/pose"] for i in IMPLS), timeout=10, what="pose and diagnostics are back")
    for impl in IMPLS:
        assert "the pose arrives again" in bridge.log_text(impl)
        # (the phone numbers only the poses it sends, so the pause is not a gap)
        assert {v.key: v.value for v in status(impl).values}["ar_pose.dropped"] == dropped[impl]


def test_auto_start_off_and_stop_on_shutdown(bridge):
    """auto_start:=false leaves the session alone on connect; stop_on_shutdown:=true stops it
    when the node exits."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(HERE.parent), env.get("PYTHONPATH", "")])
    for impl in IMPLS:
        n = len(bridge.phone.actions)
        clients = len(bridge.phone.clients)
        with open(bridge.tmp / f"{impl}_extra.log", "w") as log:
            proc = subprocess.Popen(_node_command(impl) + ["--ros-args", "-r", f"__ns:=/{impl}_extra", "-p", "host:=127.0.0.1",
                                                           "-p", f"port:={bridge.phone.control_port}", "-p", "auto_start:=false",
                                                           "-p", "stop_on_shutdown:=true"], env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                bridge.wait(lambda: len(bridge.phone.clients) > clients, timeout=20, what=f"extra {impl} node connects")
                bridge.spin(1.0)
                assert bridge.phone.actions[n:] == []                      # no START from this node
                proc.send_signal(signal.SIGINT)
                assert proc.wait(10) is not None
            finally:
                if proc.poll() is None:
                    proc.kill()
        bridge.wait(lambda: bridge.phone.actions[n:] == [pb.SessionControl.ACTION_STOP], timeout=5, what="STOP on shutdown")
        text = (bridge.tmp / f"{impl}_extra.log").read_text()
        assert "Traceback" not in text and "terminate" not in text, text
        assert bridge.call(Trigger, f"/{impl}/start", Trigger.Request()).success    # leave the session running
        bridge.wait(lambda: bridge.phone.actions[-1] == pb.SessionControl.ACTION_START, timeout=5, what="START arrives")
