"""imuninn_node_py: bridges one iMuninn phone to ROS 2 topics, TF, services and parameters.

Wraps the Python client (``pip install "imuninn[video]"``). The C++ node (src/imuninn_node.cpp)
wraps the C++ client and publishes the same interface; see the package README for the list.
"""

from __future__ import annotations

import logging
import math
import signal
import threading
import time

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from geometry_msgs.msg import PoseStamped, TransformStamped
from rcl_interfaces.msg import ParameterDescriptor, SetParametersResult
from rclpy.exceptions import InvalidParameterTypeException
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.time import Time
from sensor_msgs.msg import BatteryState, CameraInfo, CompressedImage, Image, Imu, MagneticField
from std_msgs.msg import Header
from std_srvs.srv import Trigger
from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster

import imuninn
from imuninn import depth as depth_codec
from imuninn import frames as fr
from imuninn.discovery import resolve
from imuninn.proto import imuninn_pb2 as pb

_THERMAL = {pb.DeviceHealth.THERMAL_NOMINAL: "nominal", pb.DeviceHealth.THERMAL_FAIR: "fair",
            pb.DeviceHealth.THERMAL_SERIOUS: "serious", pb.DeviceHealth.THERMAL_CRITICAL: "critical"}
_TRACKING = {pb.TRACKING_STATE_NOT_AVAILABLE: "not_available", pb.TRACKING_STATE_LIMITED: "limited",
             pb.TRACKING_STATE_NORMAL: "normal"}
# VideoFrame.format -> CompressedImage.format (the names Foxglove plays) and the FFmpeg decoder name
_CODEC = {pb.PIXEL_FORMAT_H264_NAL: "h264", pb.PIXEL_FORMAT_HEVC_NAL: "h265"}
# A phone may take this long over a change and not answer meanwhile; about 9 s were measured.
_APPLY_TIME = 20.0
_UDP_GRACE = 5.0    # seconds of frames without one UDP datagram
_IDLE_AFTER = 0.5   # a health report this long after the last sample
_POSE_GRACE = 2.0   # seconds of other samples without one pose


class _ClientLogHandler(logging.Handler):
    """Warnings of the imuninn client library go to the node's logger, and so to /rosout."""

    def __init__(self, logger):
        super().__init__(logging.WARNING)
        self._logger = logger

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.name == "imuninn.frames" and record.getMessage().startswith("no frame data for model"):
                return   # the node says this itself, with the name of its own parameter
            # Two call sites on purpose: rclpy refuses a call site that changes its severity.
            if record.levelno >= logging.ERROR:
                self._logger.error(record.getMessage())
            else:
                self._logger.warning(record.getMessage())
        except Exception:
            pass


_DECODER = {"h264": "h264", "h265": "hevc"}


def _value(v: pb.Value):
    kind = v.WhichOneof("v")
    return getattr(v, kind) if kind else None


def _param_type(spec: pb.ParamSpec) -> Parameter.Type:
    by_kind = {pb.ParamSpec.KIND_BOOL: Parameter.Type.BOOL, pb.ParamSpec.KIND_INT: Parameter.Type.INTEGER,
               pb.ParamSpec.KIND_FLOAT: Parameter.Type.DOUBLE, pb.ParamSpec.KIND_ENUM: Parameter.Type.STRING,
               pb.ParamSpec.KIND_STRING: Parameter.Type.STRING}
    if spec.kind in by_kind:
        return by_kind[spec.kind]
    by_value = {"b": Parameter.Type.BOOL, "i": Parameter.Type.INTEGER, "f": Parameter.Type.DOUBLE}
    return by_value.get(spec.current.WhichOneof("v"), Parameter.Type.STRING)


def _to_ros(v: pb.Value, type_: Parameter.Type):
    x = _value(v)
    if type_ == Parameter.Type.BOOL:
        return bool(x)
    if type_ == Parameter.Type.INTEGER:
        return int(round(x)) if x is not None else 0
    if type_ == Parameter.Type.DOUBLE:
        return float(x) if x is not None else 0.0
    return "" if x is None else str(x)


def _why(e: BaseException) -> str:
    """Text for an exception; a timeout has none of its own."""
    return str(e) or ("timed out" if "Timeout" in type(e).__name__ else type(e).__name__)


def _describe(spec: pb.ParamSpec) -> str:
    d = spec.label
    if spec.unit:
        d += f" [{spec.unit}]"
    if spec.max > spec.min:
        d += f", range {spec.min:f} .. {spec.max:f}"
    if spec.choices:
        d += ", one of: " + " ".join(spec.choices)
    if spec.apply == pb.ParamSpec.APPLY_RESTART_SESSION:
        d += " (restarts the capture session)"
    if spec.read_only:
        d += " (read only)"
    return d


class _VideoStream:
    def __init__(self, node: "ImuninnNode", stream_id: str):
        # The main video stream "rgb" publishes at the namespace root; any other video stream
        # under its own stream id.
        self.base = "" if stream_id in ("rgb", "") else stream_id + "/"
        base = self.base
        # image/h265 is created when the phone first sends HEVC (it sends H.264 today).
        self.packets = {"h264": node.create_publisher(CompressedImage, base + "image/h264", 5)} if node.video_passthrough else {}
        self.raw = node.create_publisher(Image, base + "image_raw", 2) if node.video_decode else None
        self.info = node.create_publisher(CameraInfo, base + "camera_info", 5)
        self.decoder = None       # av.CodecContext
        self.codec = None
        self.waiting_for_keyframe = True
        self.decoding = False

    def reset(self) -> None:
        self.decoder = None
        self.waiting_for_keyframe = True

    def decode(self, frame: pb.VideoFrame):
        """Newest decoded picture as an rgb8 array (H, W, 3), or None."""
        import av

        codec = _CODEC.get(frame.format)
        if codec is None or not frame.data:
            return None
        if self.decoder is None or self.codec != codec:
            self.decoder = av.CodecContext.create(_DECODER[codec], "r")
            self.decoder.thread_type = "SLICE"   # frame threading would add delay
            self.codec = codec
            self.waiting_for_keyframe = True
        if self.waiting_for_keyframe and not frame.keyframe:
            return None
        self.waiting_for_keyframe = False
        img = None
        try:
            for f in self.decoder.decode(av.Packet(bytes(frame.data))):
                img = f.to_ndarray(format="rgb24")
        except av.error.FFmpegError:
            self.reset()
            return None
        return img


class ImuninnNode(Node):
    def __init__(self) -> None:
        super().__init__("imuninn")
        client_log = logging.getLogger("imuninn")
        client_log.addHandler(_ClientLogHandler(self.get_logger()))
        client_log.propagate = False
        self.host = self.declare_parameter("host", "").value
        self.port = self.declare_parameter("port", 7420).value
        self.client_name = self.declare_parameter("client_name", "imuninn_ros").value
        self.model_override = self.declare_parameter("model", "").value
        self.frame_prefix = self.declare_parameter("frame_prefix", "").value
        self.publish_tf = self.declare_parameter("publish_tf", True).value
        self.publish_static_tf = self.declare_parameter("publish_static_tf", True).value
        self.auto_start = self.declare_parameter("auto_start", True).value
        self.stop_on_shutdown = self.declare_parameter("stop_on_shutdown", False).value
        self.stamp_source = self.declare_parameter("stamp_source", "device").value
        self.video_passthrough = self.declare_parameter("video.passthrough", True).value
        self.video_decode = self.declare_parameter("video.decode", True).value
        self.reconnect_period = self.declare_parameter("reconnect_period", 2.0).value
        self.time_sync_period = self.declare_parameter("time_sync_period", 60.0).value
        self.watchdog_timeout = self.declare_parameter("watchdog_timeout", 15.0).value
        if self.stamp_source not in ("device", "receive"):
            self.get_logger().warning(f"stamp_source must be 'device' or 'receive', got '{self.stamp_source}': using 'device'")
            self.stamp_source = "device"
        if self.video_decode:
            try:
                import av  # noqa: F401
            except ImportError:
                self.get_logger().warning("PyAV is not installed: image_raw is off (pip install 'imuninn[video]')")
                self.video_decode = False

        self.imu_pub = self.create_publisher(Imu, "imu", 50)
        self.mag_pub = self.create_publisher(MagneticField, "mag", 50)
        self.pose_pub = self.create_publisher(PoseStamped, "pose", 50)
        self.battery_pub = self.create_publisher(BatteryState, "battery", 5)
        self.diag_pub = self.create_publisher(DiagnosticArray, "/diagnostics", 5)
        self.depth_pub = self.create_publisher(Image, "depth/image_raw", 5)
        self.depth_conf_pub = self.create_publisher(Image, "depth/confidence", 5)
        self.depth_info_pub = self.create_publisher(CameraInfo, "depth/camera_info", 5)
        # Reserved for the GPS and barometer streams: "fix" (sensor_msgs/NavSatFix)
        # and "pressure" (sensor_msgs/FluidPressure). Nothing is published until the phone sends them.

        self.tf_broadcaster = TransformBroadcaster(self)
        self.static_tf_broadcaster = StaticTransformBroadcaster(self)

        self.dev: imuninn.Device | None = None
        self.conv: fr.FrameConverter | None = None   # set on connect, before `ready`
        self.ready = False
        self.lost = False
        self.config_dirty = False
        # Phone keys this node has just set: key -> (config version that carries the change, the
        # value the phone confirmed in its reply). The phone applies a change before it announces its
        # new configuration (an iPhone switching to camera mode takes about nine seconds and answers
        # no request meanwhile). Until that version is announced the parameter shows the confirmed
        # value, not the older configuration this node still has.
        self.pending: dict[str, tuple[int, pb.Value | None]] = {}
        self.heard_version = 0     # config version of the last configuration the phone sent
        self.applying_until = 0.0  # the phone may be busy with a change until then
        # Link state, on the monotonic clock (0: nothing since this connection began).
        self.last_rx = 0.0        # anything from the phone
        self.last_sample = 0.0    # a sample of a sensor stream
        self.last_udp = self.last_tcp = self.first_tcp = 0.0   # IMU, pose, health: UDP. Video, depth: TCP.
        self.flowing = False      # sensor streams are arriving, as far as this node knows
        self.udp_blocked = False
        self.connected_at = 0.0
        self.last_pose = 0.0      # a pose sample, whatever its tracking state
        self.pose_wanted = self.pose_missing = False
        self.pose_wait_from = 0.0
        self.next_connect = 0.0
        self.last_time_sync = time.monotonic()
        self.tracking = -1
        self.health: pb.DeviceHealth | None = None
        self.video: dict[str, _VideoStream] = {}
        self.video_lock = threading.Lock()
        self.keyframe_wanted: set[str] = set()   # video streams whose decoder just started
        self.warned_mirrored = False
        self.updating_from_phone = False
        self.phone_params: dict[str, tuple[str, Parameter.Type, bool]] = {}   # ros name -> (key, type, read_only)
        self.video["rgb"] = _VideoStream(self, "rgb")   # the main camera's topics exist before the phone connects

        for name, call in (("start", lambda d: d.start()), ("stop", lambda d: d.stop()),
                           ("start_recording", lambda d: d.start_recording()),
                           ("stop_recording", lambda d: d.stop_recording()),
                           ("time_sync", lambda d: f"clock offset {(d.time_sync() or 0) / 1e6:f} ms")):
            self.create_service(Trigger, name, lambda req, res, call=call: self._call_client(res, call))

        self.add_on_set_parameters_callback(self._on_set_parameters)
        self.create_timer(0.2, self._tick)
        self.create_timer(1.0, self._publish_diagnostics)

    # -- connection ------------------------------------------------------------------

    def _tick(self) -> None:
        now = time.monotonic()
        if self.dev is not None and not self.lost and self.watchdog_timeout > 0 and now - self.last_rx > self.watchdog_timeout:
            # Quiet for a while (a stopped session sends little): ask the phone something. No answer
            # means the link is dead even though the sockets have not noticed yet.
            try:
                self.dev.get_config()
                self.last_rx = time.monotonic()
                self.flowing = False   # the phone is there and has nothing to send
            except Exception as e:
                self.get_logger().warning(
                    f"no answer from the phone after {self.watchdog_timeout:.0f} s of silence: {_why(e)}")
                self.lost = True
        if self.dev is not None and self.lost:
            self.get_logger().warning(f"connection to {self.host or 'the phone'} lost, reconnecting")
            self.lost = False
            self._disconnect()
            self.next_connect = now + self.reconnect_period
        if self.dev is None:
            if now >= self.next_connect:
                self._connect()
                self.next_connect = time.monotonic() + self.reconnect_period
            return
        if self.config_dirty:
            self.config_dirty = False
            self._sync_parameters_from_phone()
        self._check_udp()
        self._check_pose()
        if self.keyframe_wanted:
            wanted, self.keyframe_wanted = self.keyframe_wanted, set()
            try:
                self.dev.subscribe(sorted(wanted))   # subscribing again makes the phone send a keyframe
            except Exception:
                pass
        # The two clocks drift apart by a millisecond or two a minute. (Not while a change is being
        # applied: the phone may not answer then.)
        applying = bool(self.pending) and now < self.applying_until
        if self.time_sync_period > 0 and now - self.last_time_sync >= self.time_sync_period and not applying:
            self.last_time_sync = now
            try:
                self.dev.time_sync()
            except Exception as e:
                self.get_logger().warning(f"time sync failed: {_why(e)}")

    def _disconnect(self) -> None:
        self.ready = False
        if self.dev is not None:
            self.dev.close()   # returns once the client thread has ended: no callback still uses self.dev
        self.dev = None

    def _connect(self) -> None:
        log = self.get_logger()
        try:
            # host: address, host:port, Bonjour device name, or "" for the first phone found
            host, port = resolve(self.host)
            if self.host and port == imuninn.DEFAULT_CONTROL_PORT:
                port = self.port   # no port in `host` and none found by discovery: the `port` parameter
            dev = imuninn.Device(host, port, self.client_name, frames="raw", model=self.model_override or None)
            dev.on("*", self._on_data)
            dev.on("__event__", self._on_event)
        except Exception as e:
            log.warning(f"cannot connect to {self.host or 'a phone'}: {_why(e)}", throttle_duration_sec=10.0)
            return
        try:
            dev.open(timeout=5.0)
        except Exception as e:
            dev.close()
            log.warning(f"cannot connect to {host}:{port}: {_why(e)}", throttle_duration_sec=10.0)
            return
        info = dev.info
        self.conv = dev.frames
        self.health = None
        self.tracking = -1
        # (A protocol version other than the client's is reported by the client library.)
        log.info(f"connected to '{info.device_name}' ({info.model}, app {info.app_version}, protocol v{info.protocol_version})")
        if self.conv.hardware is None:
            log.warning(f"no frame data for model '{info.model}': camera offsets are zero (set the 'model' parameter to override)")

        # Audio has no message type in the ROS 2 core packages: do not receive it.
        skip = [s.stream_id for s in dev.capabilities.streams if s.kind == pb.STREAM_KIND_AUDIO]
        if skip:
            dev.subscribe(skip, unsubscribe=True)

        with self.video_lock:
            for vs in self.video.values():
                vs.reset()
        self.dev = dev
        self.pending.clear()
        self.heard_version = dev.config.config_version if dev.config is not None else 0
        self.lost = False
        self.last_rx = self.connected_at = time.monotonic()
        self.last_sample = self.last_udp = self.last_tcp = self.first_tcp = self.last_pose = 0.0
        self.flowing = self.udp_blocked = False
        self.pose_wanted = self.pose_missing = False
        self.last_time_sync = time.monotonic()
        self.ready = True   # data callbacks publish from here on
        if self.publish_static_tf:
            self._publish_static_tf()
        self._declare_phone_parameters()
        if self.auto_start:
            try:
                dev.start()
            except Exception as e:
                log.warning(f"start failed: {_why(e)}")

    def _on_event(self, event: str) -> None:
        if event == "config":
            dev = self.dev
            if dev is not None and dev.config is not None:
                self.heard_version = dev.config.config_version
            self.config_dirty = True
        elif event == "disconnected" and self.ready:
            self.lost = True

    def _call_client(self, res: Trigger.Response, call) -> Trigger.Response:
        if self.dev is None or not self.dev.connected:
            res.success = False
            res.message = "not connected to the phone"
            return res
        try:
            out = call(self.dev)
            res.success = True
            res.message = out if isinstance(out, str) else ""
        except Exception as e:
            res.success = False
            res.message = _why(e)
        return res

    # -- link --------------------------------------------------------------------------

    def _expected(self) -> tuple[bool, bool, float]:
        """What the phone's configuration says should arrive: a sensor stream that travels over UDP,
        the AR pose, and how often the phone reports its health (0: never). Health is sent whether
        or not a session runs."""
        dev = self.dev
        config = dev.config if dev is not None else None
        if config is None:
            return False, False, 0.0
        kinds = {s.stream_id: s.kind for s in dev.capabilities.streams}
        sensors, pose, health_period = False, False, 0.0
        for s in config.streams:
            if not s.enabled:
                continue
            kind = kinds.get(s.stream_id)
            if kind == pb.STREAM_KIND_POSE and config.mode == pb.SESSION_MODE_AR:
                sensors = pose = True
            if kind == pb.STREAM_KIND_IMU:
                sensors = True
            if kind == pb.STREAM_KIND_HEALTH:
                hz = _value(s.params["rate_hz"]) if "rate_hz" in s.params else 0.2
                health_period = 1.0 / max(float(hz or 0.0), 0.1)
        return sensors, pose, health_period

    def _check_udp(self) -> None:
        """The phone sends IMU, pose and health to a UDP port this node opened. A firewall on this
        computer, or client isolation on the Wi-Fi, drops them without a trace while video and depth
        (TCP, connected from here) still arrive."""
        if self.last_udp:
            if self.udp_blocked:
                self.udp_blocked = False
                self.get_logger().info("IMU, pose and health data arrive now")
            return
        if self.udp_blocked:
            return
        sensors, _, health_period = self._expected()
        now = time.monotonic()
        with_frames = sensors and self.first_tcp and now - self.first_tcp > _UDP_GRACE and now - self.last_tcp < 2.0
        with_health = health_period > 0 and now - self.connected_at > max(2 * _UDP_GRACE, 2.5 * health_period)
        if not with_frames and not with_health:
            return
        self.udp_blocked = True
        self.get_logger().warning(
            f"no IMU, pose or health data from {self.host or 'the phone'}{' while video or depth arrives' if with_frames else ''}. "
            "They come over UDP: allow incoming UDP from the phone in this computer's firewall, and switch off "
            "client isolation on the Wi-Fi")

    def _check_pose(self) -> None:
        """In AR mode a pose comes with every camera frame. A phone that has none to give sends none:
        an Android phone does that while its AR tracking is limited. The other streams go on, and
        pose and /tf simply stop."""
        now = time.monotonic()
        arriving = bool(self.last_udp) and now - self.last_sample < 1.0   # other samples are coming in
        wanted = arriving and self._expected()[1]
        if wanted and not self.pose_wanted:
            self.pose_wait_from = now
        self.pose_wanted = wanted
        missing = wanted and now - max(self.last_pose, self.pose_wait_from) > _POSE_GRACE
        if missing and not self.pose_missing:
            self.get_logger().warning(f"no pose from {self.host or 'the phone'}: its AR tracking is limited. "
                                      "pose and /tf pause until the phone tracks again")
        if self.pose_missing and wanted and not missing:
            self.get_logger().info("the pose arrives again")
        self.pose_missing = missing

    # -- stamps and frames -------------------------------------------------------------

    def _stamp(self, header: pb.Header):
        if self.stamp_source == "device":
            return Time(nanoseconds=self.dev.to_pc_time_ns(header.device_time_ns)).to_msg()
        return Time(nanoseconds=time.time_ns()).to_msg()

    def _frame(self, name: str) -> str:
        return self.frame_prefix + name

    @staticmethod
    def _fill_transform(t, tf) -> None:
        pos, quat = fr.pos_quat_from_tf(tf)
        t.translation.x, t.translation.y, t.translation.z = (float(v) for v in pos)
        t.rotation.x, t.rotation.y, t.rotation.z, t.rotation.w = (float(v) for v in quat)

    def _publish_static_tf(self) -> None:
        ph = self.conv.hardware
        named = [(f, ph.device_tf(f)) for f in ph.frames if f != "device"] if ph is not None else []
        named.append(("imu", fr.make_tf()))
        tfs = []
        for name, tf in named:
            t = TransformStamped()
            t.header.stamp = self.get_clock().now().to_msg()
            t.header.frame_id = self._frame("device")
            t.child_frame_id = self._frame(name)
            self._fill_transform(t.transform, tf)
            tfs.append(t)
        self.static_tf_broadcaster.sendTransform(tfs)

    # -- data --------------------------------------------------------------------------

    def _on_data(self, stream: str, sample) -> None:
        if not self.ready:
            return
        now = self.last_rx = time.monotonic()
        if isinstance(sample, (pb.ImuSample, pb.PoseSample)):
            self.last_sample = self.last_udp = now
            self.flowing = True
        elif isinstance(sample, (pb.VideoFrame, pb.DepthFrame)):
            self.last_sample = self.last_tcp = now
            self.first_tcp = self.first_tcp or now
            self.flowing = True
        elif isinstance(sample, pb.DeviceHealth):
            self.last_udp = now
            # The phone reports while its sensor streams are silent: the session is stopped, the link is fine.
            if now - self.last_sample > _IDLE_AFTER:
                self.flowing = False
        try:
            if isinstance(sample, pb.ImuSample):
                self._on_imu(sample)
            elif isinstance(sample, pb.PoseSample):
                self._on_pose(sample)
            elif isinstance(sample, pb.VideoFrame):
                self._on_video(sample)
            elif isinstance(sample, pb.DepthFrame):
                self._on_depth(sample)
            elif isinstance(sample, pb.DeviceHealth):
                self._on_health(sample)
            elif isinstance(sample, pb.Gap):
                self._on_gap(sample)
        except Exception as e:   # never let one bad sample stop the client thread
            if self.context.ok():   # (after Ctrl-C the publishers are gone before the client is closed)
                self.get_logger().warning(f"{stream}: {e}", throttle_duration_sec=5.0)

    def _on_imu(self, s: pb.ImuSample) -> None:
        imu = self.conv.imu(s)
        m = Imu()
        m.header.stamp = self._stamp(s.header)
        m.header.frame_id = self._frame("imu")
        m.orientation_covariance[0] = -1.0   # no orientation estimate in this message (REP 145)
        m.angular_velocity.x, m.angular_velocity.y, m.angular_velocity.z = (float(v) for v in imu.gyro)
        m.linear_acceleration.x, m.linear_acceleration.y, m.linear_acceleration.z = (float(v) for v in imu.accel)
        self.imu_pub.publish(m)
        if s.HasField("mag") and (s.mag.x != 0 or s.mag.y != 0 or s.mag.z != 0):
            mm = MagneticField()
            mm.header = m.header
            mm.magnetic_field.x = s.mag.x * 1e-6   # uT -> T
            mm.magnetic_field.y = s.mag.y * 1e-6
            mm.magnetic_field.z = s.mag.z * 1e-6
            self.mag_pub.publish(mm)

    def _on_pose(self, s: pb.PoseSample) -> None:
        self.last_pose = time.monotonic()
        self.tracking = s.tracking
        if s.tracking == pb.TRACKING_STATE_NOT_AVAILABLE:
            return   # no pose to report
        t = TransformStamped()
        t.header.stamp = self._stamp(s.header)
        t.header.frame_id = self._frame("world")
        t.child_frame_id = self._frame("device")
        self._fill_transform(t.transform, self.conv.pose(s).world_tf_device)
        p = PoseStamped()
        p.header = t.header
        p.pose.position.x = t.transform.translation.x
        p.pose.position.y = t.transform.translation.y
        p.pose.position.z = t.transform.translation.z
        p.pose.orientation = t.transform.rotation
        self.pose_pub.publish(p)
        if self.publish_tf:
            self.tf_broadcaster.sendTransform(t)

    @staticmethod
    def _camera_info(k: pb.Intrinsics, width: int, height: int, header: Header) -> CameraInfo:
        ci = CameraInfo()
        ci.header = header
        ci.width = k.width or width
        ci.height = k.height or height
        ci.distortion_model = "plumb_bob"
        d = [float(v) for v in k.distortion]
        ci.d = d + [0.0] * max(0, 5 - len(d))
        ci.k = [k.fx, 0.0, k.cx, 0.0, k.fy, k.cy, 0.0, 0.0, 1.0]
        ci.r = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
        ci.p = [k.fx, 0.0, k.cx, 0.0, 0.0, k.fy, k.cy, 0.0, 0.0, 0.0, 1.0, 0.0]
        return ci

    def _warn_mirrored(self, mirrored: bool) -> None:
        if mirrored and not self.warned_mirrored:
            self.warned_mirrored = True
            self.get_logger().warning("the phone sends a mirrored image: camera_info describes the image as sent, "
                                      "turn mirroring off on the phone for metric use")

    def _on_video(self, f: pb.VideoFrame) -> None:
        with self.video_lock:
            vs = self.video.get(f.header.stream_id)
            if vs is None:
                vs = self.video[f.header.stream_id] = _VideoStream(self, f.header.stream_id)
            header = Header()
            header.stamp = self._stamp(f.header)
            header.frame_id = self._frame(f"cam_{fr.camera_name(f.camera, 'main')}_optical")
            self._warn_mirrored(f.mirrored)
            vs.info.publish(self._camera_info(f.intrinsics, f.width, f.height, header))

            # The encoded frame as sent (Annex B, parameter sets on keyframes).
            codec = _CODEC.get(f.format)
            pub = vs.packets.get(codec)
            if pub is None and codec is not None and self.video_passthrough:
                pub = vs.packets[codec] = self.create_publisher(CompressedImage, f"{vs.base}image/{codec}", 5)
            if pub is not None and pub.get_subscription_count() > 0:
                m = CompressedImage()
                m.header = header
                m.format = codec
                m.data = f.data
                pub.publish(m)
            if vs.raw is None:
                return
            # Decode only while somebody listens. Decoding has to start at a keyframe: the timer
            # then subscribes to the stream again, which makes the phone send one right away.
            if vs.raw.get_subscription_count() == 0:
                vs.reset()
                vs.decoding = False
                return
            if not vs.decoding and not f.keyframe:
                self.keyframe_wanted.add(f.header.stream_id)
            vs.decoding = True
            img = vs.decode(f)
            if img is None:
                return
            m = Image()
            m.header = header
            m.height, m.width = int(img.shape[0]), int(img.shape[1])
            m.encoding = "rgb8"
            m.step = m.width * 3
            m.data = img.tobytes()
            vs.raw.publish(m)

    def _on_depth(self, f: pb.DepthFrame) -> None:
        header = Header()
        header.stamp = self._stamp(f.header)
        header.frame_id = self._frame(f"cam_{fr.camera_name(f.camera, self.conv.ar_camera)}_optical")
        self._warn_mirrored(f.mirrored)
        self.depth_info_pub.publish(self._camera_info(f.intrinsics, f.width, f.height, header))
        want_depth = self.depth_pub.get_subscription_count() > 0
        want_conf = self.depth_conf_pub.get_subscription_count() > 0 and len(f.confidence) > 0
        if not want_depth and not want_conf:
            return
        try:
            depth_mm, conf = depth_codec.decode(f, upright=False)   # native orientation, like the intrinsics
        except Exception as e:
            self.get_logger().warning(f"depth frame dropped: {e}", throttle_duration_sec=5.0)
            return
        if want_depth:
            m = Image()
            m.header = header
            m.width, m.height = f.width, f.height
            m.encoding = "16UC1"   # millimetres, 0 = invalid (REP 118)
            m.is_bigendian = 0
            m.step = f.width * 2
            m.data = depth_mm.astype("<u2", copy=False).tobytes()
            self.depth_pub.publish(m)
        if want_conf and conf is not None:
            m = Image()
            m.header = header
            m.width, m.height = f.width, f.height
            m.encoding = "mono8"   # ARKit: 0 low, 1 medium, 2 high
            m.step = f.width
            m.data = conf.tobytes()
            self.depth_conf_pub.publish(m)

    def _on_health(self, h: pb.DeviceHealth) -> None:
        self.health = h
        b = BatteryState()
        b.header.stamp = self._stamp(h.header)
        b.header.frame_id = self._frame("device")
        b.voltage = b.temperature = b.current = b.charge = b.capacity = b.design_capacity = math.nan
        b.percentage = math.nan if h.battery_level < 0 else float(h.battery_level)
        b.power_supply_status = {
            pb.DeviceHealth.BATTERY_UNPLUGGED: BatteryState.POWER_SUPPLY_STATUS_DISCHARGING,
            pb.DeviceHealth.BATTERY_CHARGING: BatteryState.POWER_SUPPLY_STATUS_CHARGING,
            pb.DeviceHealth.BATTERY_FULL: BatteryState.POWER_SUPPLY_STATUS_FULL,
        }.get(h.battery_state, BatteryState.POWER_SUPPLY_STATUS_UNKNOWN)
        b.power_supply_health = (BatteryState.POWER_SUPPLY_HEALTH_OVERHEAT if h.thermal >= pb.DeviceHealth.THERMAL_SERIOUS
                                 else BatteryState.POWER_SUPPLY_HEALTH_UNKNOWN)
        b.power_supply_technology = BatteryState.POWER_SUPPLY_TECHNOLOGY_LION
        b.present = True
        self.battery_pub.publish(b)

    def _on_gap(self, g: pb.Gap) -> None:
        self.get_logger().info(f"stream '{g.header.stream_id}' interrupted: {g.reason}")
        with self.video_lock:
            vs = self.video.get(g.header.stream_id)
            if vs is not None:
                vs.reset()

    # -- diagnostics -------------------------------------------------------------------

    def _publish_diagnostics(self) -> None:
        st = DiagnosticStatus()
        st.name = f"{self.get_fully_qualified_name()}: phone"
        dev = self.dev
        connected = dev is not None and dev.connected
        values = {"connected": "true" if connected else "false", "host": self.host}
        if not connected:
            st.level = DiagnosticStatus.ERROR
            st.message = "not connected"
        else:
            info = dev.info
            st.hardware_id = info.device_id
            st.level = DiagnosticStatus.OK
            st.message = "connected"
            values.update(device_name=info.device_name, model=info.model, app_version=info.app_version,
                          protocol_version=str(info.protocol_version),
                          clock_offset_ms=f"{(dev.clock_offset_ns or 0) / 1e6:f}")
            # The tracking state comes with each pose: one from a while ago says nothing about now.
            tracking = self.tracking if time.monotonic() - self.last_pose <= _POSE_GRACE else -1
            if self.pose_missing:
                values["tracking"] = "no_pose"
                st.level = DiagnosticStatus.WARN
                st.message = "AR tracking limited: no pose from the phone"
            elif tracking >= 0:
                values["tracking"] = _TRACKING.get(tracking, "unknown")
                if tracking in (pb.TRACKING_STATE_LIMITED, pb.TRACKING_STATE_NOT_AVAILABLE):
                    st.level = DiagnosticStatus.WARN
                    st.message = "AR tracking " + _TRACKING[tracking]
            h = self.health
            if h is not None:
                thermal = _THERMAL.get(h.thermal, "unknown")
                values.update(thermal=thermal, battery_level=f"{h.battery_level:f}",
                              low_power_mode="true" if h.low_power_mode else "false",
                              phone_pose_hz=f"{h.pose_hz:f}", phone_imu_hz=f"{h.imu_hz:f}",
                              phone_video_fps=f"{h.video_fps:f}", phone_depth_hz=f"{h.depth_hz:f}",
                              phone_video_kbps=f"{h.video_kbps:f}", encoder_dropped=str(h.encoder_dropped))
                if h.thermal >= pb.DeviceHealth.THERMAL_SERIOUS:
                    st.level = DiagnosticStatus.ERROR if h.thermal == pb.DeviceHealth.THERMAL_CRITICAL else DiagnosticStatus.WARN
                    st.message = "thermal state " + thermal
            for stream_id, s in sorted(dict(dev.stats).items()):
                values[f"{stream_id}.received"] = str(s.count)
                values[f"{stream_id}.dropped"] = str(s.dropped)
            now = time.monotonic()
            values["last_data_age_s"] = f"{now - self.last_rx:.1f}"
            if self.udp_blocked:
                st.level = max(st.level, DiagnosticStatus.WARN)
                st.message = "no IMU, pose or health data: UDP from the phone does not arrive"
            # Samples were arriving and stopped, and no health report came after them either.
            _, _, health_period = self._expected()
            silent = now - self.last_sample
            if self.flowing and health_period > 0 and silent > max(2.0, 1.2 * health_period + 0.5):
                st.level = max(st.level, DiagnosticStatus.WARN)
                st.message = f"no data for {int(silent)} s"
        st.values = [KeyValue(key=k, value=v) for k, v in values.items()]
        arr = DiagnosticArray()
        arr.header.stamp = self.get_clock().now().to_msg()
        arr.status = [st]
        self.diag_pub.publish(arr)

    # -- phone parameters <-> ROS parameters -------------------------------------------

    def _phone_values(self) -> dict[str, pb.Value]:
        """Current phone values keyed "session.mode", "session.<key>", "<stream>.enabled", "<stream>.<key>"."""
        cfg = self.dev.config
        out = {"session.mode": pb.Value(s="camera" if cfg.mode == pb.SESSION_MODE_CAMERA else "ar")}
        for k, v in cfg.session_params.items():
            out["session." + k] = v
        for s in cfg.streams:
            out[s.stream_id + ".enabled"] = pb.Value(b=s.enabled)
            for k, v in s.params.items():
                out[f"{s.stream_id}.{k}"] = v
        return out

    def _declare_one(self, key: str, type_: Parameter.Type, description: str, read_only: bool, current: pb.Value,
                     overrides: list) -> None:
        name = "phone." + key
        phone_value = _to_ros(current, type_)
        self.phone_params[name] = (key, type_, read_only)
        if self.has_parameter(name):   # reconnect: the phone's value wins
            self._set_from_phone(name, type_, phone_value)
            return
        descriptor = ParameterDescriptor(description=description)
        self.updating_from_phone = True
        try:
            try:
                value = self.declare_parameter(name, phone_value, descriptor).value
            except InvalidParameterTypeException:
                self.get_logger().warning(f"start-up value for {name} ignored: wrong type, the phone expects "
                                          f"{type_.name.lower()}")
                value = self.declare_parameter(name, phone_value, descriptor, ignore_override=True).value
        except Exception as e:
            del self.phone_params[name]
            self.get_logger().warning(f"parameter {name}: {e}")
            return
        finally:
            self.updating_from_phone = False
        # A value given at start-up (launch file, YAML, -p) is sent to the phone.
        if not read_only and value != phone_value:
            overrides.append(Parameter(name, type_, value))

    def _declare_phone_parameters(self) -> None:
        caps = self.dev.capabilities
        values = self._phone_values()
        overrides: list[Parameter] = []
        has_mode = False
        for spec in caps.session_params:
            key = "session." + spec.key
            has_mode = has_mode or spec.key == "mode"
            type_ = Parameter.Type.STRING if spec.key == "mode" else _param_type(spec)
            self._declare_one(key, type_, _describe(spec), spec.read_only, values.get(key, spec.current), overrides)
        if not has_mode:
            self._declare_one("session.mode", Parameter.Type.STRING, "Session mode, one of: ar camera", False,
                              values["session.mode"], overrides)
        for stream in caps.streams:
            key = stream.stream_id + ".enabled"
            self._declare_one(key, Parameter.Type.BOOL, f"Stream '{stream.stream_id}' enabled", False,
                              values.get(key, pb.Value(b=False)), overrides)
            for spec in stream.params:
                key = f"{stream.stream_id}.{spec.key}"
                self._declare_one(key, _param_type(spec), _describe(spec), spec.read_only, values.get(key, spec.current), overrides)
        for p in overrides:
            r = self._send_to_phone(p)
            if not r.successful:
                self.get_logger().warning(f"start-up value for {p.name} not applied: {r.reason}")

    def _set_from_phone(self, name: str, type_: Parameter.Type, value) -> None:
        self.updating_from_phone = True
        try:
            if self.get_parameter(name).value != value:
                self.set_parameters([Parameter(name, type_, value)])
        except Exception as e:
            self.get_logger().warning(f"parameter {name}: {e}")
        finally:
            self.updating_from_phone = False

    def _sync_parameters_from_phone(self) -> None:
        if self.dev is None:
            return
        values = self._phone_values()
        heard = self.heard_version
        self.pending = {key: p for key, p in self.pending.items() if p[0] > heard}
        for name, (key, type_, _ro) in self.phone_params.items():
            if key in self.pending:
                confirmed = self.pending[key][1]
                if confirmed is not None:
                    self._set_from_phone(name, type_, _to_ros(confirmed, type_))
            elif key in values:
                self._set_from_phone(name, type_, _to_ros(values[key], type_))

    def _send_to_phone(self, p: Parameter) -> SetParametersResult:
        entry = self.phone_params.get(p.name)
        if entry is None:
            return SetParametersResult(successful=False, reason="unknown phone parameter")
        key, type_, read_only = entry
        if read_only:
            return SetParametersResult(successful=False, reason="read-only on the phone")
        if self.dev is None or not self.dev.connected:
            return SetParametersResult(successful=False, reason="not connected to the phone")
        value = p.value
        if type_ == Parameter.Type.DOUBLE:
            value = float(value)
        if key == "session.mode" and value not in ("ar", "camera"):
            # Checked here as well as in the client, so the reason is this one with every client version.
            return SetParametersResult(successful=False, reason=f'session.mode must be "ar" or "camera", got "{value}"')
        rejected = pb.ConfigResult.FieldResult.STATUS_REJECTED
        try:
            for _attempt in range(2):
                result = self.dev.set(key, value)
                # "config_version" rejected = the phone's settings changed since we last heard. The
                # client took the current version from the reply, so one more try goes through.
                if not any(f.key == "config_version" and f.status == rejected for f in result.fields):
                    break
        except Exception as e:
            return SetParametersResult(successful=False, reason=_why(e))
        for f in result.fields:
            if f.status == rejected:
                reason = f"rejected by the phone: {f.key}" + (f" ({f.reason})" if f.reason else "")
                return SetParametersResult(successful=False, reason=reason)
        # The reply carries the value now in effect (clamped, if the phone clamped it). The
        # configuration that contains it is announced once the phone has applied the change.
        confirmed = next((f.effective for f in result.fields if f.key == key and f.HasField("effective")), None)
        self.pending[key] = (result.config_version, confirmed)
        self.applying_until = time.monotonic() + _APPLY_TIME
        self.config_dirty = True
        clamped = pb.ConfigResult.FieldResult.STATUS_CLAMPED
        if confirmed is not None and any(f.key == key and f.status == clamped for f in result.fields):
            # Only in the log: rclcpp drops the reason of a successful set, so the answer cannot carry it in both nodes.
            self.get_logger().warning(f"{p.name}: the phone set {_to_ros(confirmed, type_)} (asked for {value})")
        return SetParametersResult(successful=True)

    def _on_set_parameters(self, params: list[Parameter]) -> SetParametersResult:
        if self.updating_from_phone:
            return SetParametersResult(successful=True)
        for p in params:
            if not p.name.startswith("phone."):
                continue
            r = self._send_to_phone(p)
            if not r.successful:
                return r
        return SetParametersResult(successful=True)

    def destroy_node(self) -> None:
        if self.stop_on_shutdown and self.dev is not None and self.dev.connected:
            try:
                self.dev.stop()
            except Exception:
                pass
        self._disconnect()
        super().destroy_node()


def main(args=None) -> None:
    rclpy.init(args=args)
    node = ImuninnNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        # `ros2 launch` forwards Ctrl-C on top of the terminal's own SIGINT: a second one must
        # not interrupt the clean-up.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
