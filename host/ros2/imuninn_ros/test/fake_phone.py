"""A stand-in for the phone, for tests: speaks the iMuninn protocol on localhost.

Control WebSocket (Hello / Welcome, config, session control, time sync), length-prefixed TCP
data (video, depth) and UDP data (IMU, pose, health). After START it sends a deterministic
sequence: sample i of every stream is a pure function of i, so two bridge nodes fed by it must
publish the same values.

    python3 fake_phone.py [control_port]      # run standalone and try a node against it
"""

from __future__ import annotations

import asyncio
import math
import socket
import struct
import threading
import time
from pathlib import Path

import lz4.block
from websockets.asyncio.server import serve

from imuninn.proto import imuninn_pb2 as pb

DATA = Path(__file__).parent / "data"
MODEL = "iPhone18,1"            # iPhone 17 Pro
DEPTH_W, DEPTH_H = 64, 48
VIDEO_W, VIDEO_H = 64, 48
PROTOCOL = 9           # SessionControl is answered with a SessionState (v8), as the apps do


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def access_units(codec: str = "h264") -> list[bytes]:
    """A fixture stream split at its access unit delimiters (H.264: NAL type 9, HEVC: type 35).
    12 frames of ffmpeg's test pattern, a keyframe every 6, no B-frames."""
    name, aud = {"h264": ("testsrc_64x48.h264", b"\x00\x00\x00\x01\x09"),
                 "hevc": ("testsrc_64x48.h265", b"\x00\x00\x00\x01\x46\x01")}[codec]
    raw = (DATA / name).read_bytes()
    starts = []
    i = raw.find(aud)
    while i >= 0:
        starts.append(i)
        i = raw.find(aud, i + 1)
    return [raw[a:b] for a, b in zip(starts, starts[1:] + [len(raw)])]


def h264_access_units() -> list[bytes]:
    return access_units("h264")


def apple_lz4(raw: bytes, block: int = 4096) -> bytes:
    """Apple COMPRESSION_LZ4 framing: bv41 blocks that reference earlier output, one raw bv4-
    block, bv4$ terminator."""
    out = bytearray()
    for n, i in enumerate(range(0, len(raw), block)):
        chunk = raw[i:i + block]
        if n == 1:   # exercise the uncompressed block type too
            out += b"bv4-" + struct.pack("<I", len(chunk)) + chunk
            continue
        comp = lz4.block.compress(chunk, store_size=False, dict=raw[max(0, i - 65536):i]) if i else \
            lz4.block.compress(chunk, store_size=False)
        out += b"bv41" + struct.pack("<II", len(chunk), len(comp)) + comp
    return bytes(out + b"bv4$")


def depth_image(i: int):
    """(depth uint16 mm, confidence uint8) for frame i, as bytes in row-major order."""
    import numpy as np

    y, x = np.mgrid[0:DEPTH_H, 0:DEPTH_W]
    depth = ((500 + 7 * x + 13 * y + i) % 65536).astype("<u2")
    depth[(x + y + i) % 11 == 0] = 0                      # invalid pixels
    conf = ((x + y + i) % 3).astype(np.uint8)
    return depth.tobytes(), conf.tobytes()


def depth_index(depth: bytes) -> int:
    """Frame number of a depth image made by :func:`depth_image` (from its first valid pixel)."""
    d00, d10 = struct.unpack_from("<HH", depth)
    return d00 - 500 if d00 else d10 - 507


# What a phone with a later protocol version may send to a client built for this one: a control
# message and a data message whose body is a field this schema does not have. Both decode as a
# message with no body set, which clients have to ignore.
NEWER_CONTROL_BODY = bytes([0xFA, 0x05, 0x02, 0x08, 0x01])                  # ControlMessage field 95
NEWER_DATA = bytes([0xE2, 0x03, 0x0B, 0x0A, 0x09, 0x0A, 0x03]) + b"new" + bytes([0x10, 0x01, 0x18, 0x01])  # DataMessage field 60


def _header(stream: str, i: int, t_ns: int) -> pb.Header:
    """Header of sample i taken at device time t_ns."""
    return pb.Header(stream_id=stream, seq=i, device_time_ns=t_ns, protocol_version=PROTOCOL)


def imu_sample(i: int, t: int) -> pb.DataMessage:
    m = pb.DataMessage()
    m.imu.header.CopyFrom(_header("imu", i, t))
    m.imu.accel.x, m.imu.accel.y, m.imu.accel.z = 0.1 * math.sin(i), 0.2, -9.80665
    m.imu.gyro.x, m.imu.gyro.y, m.imu.gyro.z = float(i), 0.01 * i, -0.5
    m.imu.mag.x, m.imu.mag.y, m.imu.mag.z = 20.0, -5.0, 40.0 + i
    return m


def pose_sample(i: int, t: int) -> pb.DataMessage:
    m = pb.DataMessage()
    m.pose.header.CopyFrom(_header("ar_pose", i, t))
    a = 0.05 * i
    m.pose.position.x, m.pose.position.y, m.pose.position.z = 0.01 * i, 1.2 + 0.001 * i, -0.3
    # rotation about a tilted axis, so every component of the quaternion is exercised
    ax = (0.36, 0.48, 0.8)
    s = math.sin(a / 2)
    m.pose.orientation.x, m.pose.orientation.y, m.pose.orientation.z, m.pose.orientation.w = ax[0] * s, ax[1] * s, ax[2] * s, math.cos(a / 2)
    m.pose.tracking = pb.TRACKING_STATE_NORMAL
    return m


def _intrinsics(k: pb.Intrinsics, w: int, h: int) -> None:
    k.width, k.height, k.fx, k.fy, k.cx, k.cy = w, h, 0.9 * w, 0.91 * w, w / 2 - 0.5, h / 2 + 0.25


def video_frame(i: int, t: int, units: list[bytes], codec: str = "h264", unit: int | None = None) -> pb.DataMessage:
    """Frame i of the video stream carrying access unit `unit` of the fixture (default: i)."""
    unit = (i if unit is None else unit) % len(units)
    m = pb.DataMessage()
    v = m.video
    v.header.CopyFrom(_header("rgb", i, t))
    v.format = pb.PIXEL_FORMAT_HEVC_NAL if codec == "hevc" else pb.PIXEL_FORMAT_H264_NAL
    v.width, v.height = VIDEO_W, VIDEO_H
    v.data = units[unit]
    v.keyframe = unit % 6 == 0   # the fixture has an IDR every 6 frames
    v.rotation_deg = 90
    v.camera = "back_wide"
    _intrinsics(v.intrinsics, VIDEO_W, VIDEO_H)
    return m


def depth_frame(i: int, t: int) -> pb.DataMessage:
    m = pb.DataMessage()
    d = m.depth
    d.header.CopyFrom(_header("depth", i, t))
    d.width, d.height = DEPTH_W, DEPTH_H
    d.compression = pb.DEPTH_COMPRESSION_LZ4
    depth, conf = depth_image(i)
    d.depth_mm = apple_lz4(depth)
    d.confidence = apple_lz4(conf, block=1024)
    d.rotation_deg = 90
    d.camera = "back_wide"
    _intrinsics(d.intrinsics, DEPTH_W, DEPTH_H)
    return m


def health_sample(i: int, t: int, session: pb.SessionState | None = None) -> pb.DataMessage:
    m = pb.DataMessage()
    h = m.health
    h.header.CopyFrom(_header("health", i, t))
    h.thermal = pb.DeviceHealth.THERMAL_FAIR
    h.battery_level = 0.75
    h.battery_state = pb.DeviceHealth.BATTERY_CHARGING
    h.imu_hz, h.pose_hz, h.video_fps, h.depth_hz = 100.0, 60.0, 30.0, 30.0
    if session is not None:
        h.session.CopyFrom(session)
    return m


def _spec(key, label, kind, current, **kw) -> pb.ParamSpec:
    s = pb.ParamSpec(key=key, label=label, kind=kind, apply=pb.ParamSpec.APPLY_IMMEDIATE, **kw)
    for field, type_ in (("b", bool), ("i", int), ("f", float), ("s", str)):
        if type(current) is type_:
            setattr(s.current, field, current)
    return s


class FakePhone:
    def __init__(self, control_port: int | None = None):
        self.control_port = control_port or free_port()
        self.tcp_port = free_port()
        self.clients: dict[int, dict] = {}
        self.next_client_id = 7
        self.started = asyncio.Event()
        self.actions: list[int] = []            # SessionControl actions received
        self.unsubscribed: set[str] = set()
        self.subscribed: list[list[str]] = []    # every Subscribe (not unsubscribe) received
        self.get_config_count = 0
        self.time_sync_count = 0                 # TimeSyncPing messages answered
        self.mute = False                        # True: a dead link (sockets stay open, nothing is answered or sent)
        self.no_udp = False                      # True: UDP data is lost on the way (a firewall on the PC)
        self.idle_health = False                 # True: health reports also while the session is stopped (as the phone does)
        self.no_pose = False                     # True: no pose to give (an Android phone while AR tracking is limited)
        self.lease_enabled = False               # True: one writer at a time, like the real phone
        self.writer: int | None = None
        self.video_codec = "h264"                # tests switch it to "hevc"
        self.video_unit = 0                      # next access unit of the fixture to send
        self.hold_keyframes = False              # True: no keyframe until a client subscribes to rgb again
        self.config_changed_delay = 0.0          # seconds between the reply to SetConfig and ConfigChanged
        self.busy_while_applying = False         # True: no request is answered during that delay (an iPhone
                                                 # restarting its capture session for a mode switch: about 9 s)
        self.busy_until = 0.0                    # event-loop time
        self.announce_config = True              # False: no ConfigChanged at all
        self.newer = False                       # True: also send what a later protocol version would (see NEWER_*)
        self.newer_sent = 0                      # data messages with an unknown body sent so far
        self.units = {c: access_units(c) for c in ("h264", "hevc")}
        self.t0 = 5_000_000_000                  # device clock origin, not the wall clock
        self.mono0 = time.monotonic_ns()
        self.specs = {
            "session": [_spec("mode", "Session mode", pb.ParamSpec.KIND_ENUM, "ar", choices=["ar", "camera"]),
                        _spec("black_screen", "Black screen", pb.ParamSpec.KIND_BOOL, False)],
            "imu": [_spec("rate_hz", "IMU rate", pb.ParamSpec.KIND_INT, 100, unit="Hz", min=10, max=200, step=10)],
            "ar_pose": [],
            "rgb": [_spec("exposure_mode", "Exposure", pb.ParamSpec.KIND_ENUM, "auto", choices=["auto", "manual"]),
                    _spec("zoom", "Zoom", pb.ParamSpec.KIND_FLOAT, 1.0, min=1, max=10),
                    _spec("lens_count", "Lenses", pb.ParamSpec.KIND_INT, 3, read_only=True)],
            "depth": [],
            "health": [_spec("rate_hz", "Health report rate", pb.ParamSpec.KIND_FLOAT, 2.0, unit="Hz", min=0.1, max=5)],
            "audio": [],
        }
        kinds = {"imu": pb.STREAM_KIND_IMU, "ar_pose": pb.STREAM_KIND_POSE, "rgb": pb.STREAM_KIND_VIDEO,
                 "depth": pb.STREAM_KIND_DEPTH, "health": pb.STREAM_KIND_HEALTH, "audio": pb.STREAM_KIND_AUDIO}
        self.kinds = kinds
        self.config = pb.DeviceConfig(config_version=1, mode=pb.SESSION_MODE_AR)
        self.config.session_params["black_screen"].b = False
        for sid in kinds:
            sc = self.config.streams.add(stream_id=sid, enabled=sid != "audio")
            for spec in self.specs[sid]:
                sc.params[spec.key].CopyFrom(spec.current)
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    # -- protocol ------------------------------------------------------------------------

    def device_time_ns(self) -> int:
        return self.t0 + time.monotonic_ns() - self.mono0

    def session_state(self) -> pb.SessionState:
        """What the phone's status screen shows (v8)."""
        ar = self.config.mode != pb.SESSION_MODE_CAMERA
        st = pb.SessionState(session_running=self.started.is_set(), previewing=True, mode="ar" if ar else "camera")
        st.tracking = (pb.TRACKING_STATE_NOT_AVAILABLE if not ar else
                       pb.TRACKING_STATE_LIMITED if self.no_pose else pb.TRACKING_STATE_NORMAL)
        st.black_screen = self.config.session_params["black_screen"].b
        clients = dict(self.clients)
        if self.writer in clients:
            st.writer = clients[self.writer]["name"]
        for cid, c in sorted(clients.items()):
            st.clients.add(id=cid, name=c["name"], host=c["udp"][0], writer=cid == self.writer)
        return st

    def capabilities(self) -> pb.Capabilities:
        caps = pb.Capabilities()
        caps.device.CopyFrom(self.device_info())
        for sid, kind in self.kinds.items():
            d = caps.streams.add(stream_id=sid, kind=kind)
            d.params.extend(self.specs[sid])
        caps.session_params.extend(self.specs["session"])
        caps.config.CopyFrom(self.config)
        return caps

    def device_info(self) -> pb.DeviceInfo:
        return pb.DeviceInfo(device_id="fake-0001", device_name="Fake iPhone", model=MODEL, platform=pb.PLATFORM_IOS,
                             os_version="26.1", protocol_version=PROTOCOL, app_version="0.3.0", has_lidar=True,
                             frame_convention=1, ar_capture_device_type="AVCaptureDeviceTypeBuiltInWideAngleCamera")

    def _apply(self, patch: pb.DeviceConfig, base_version: int = 0) -> pb.ConfigResult:
        res = pb.ConfigResult()
        F = pb.ConfigResult.FieldResult
        if base_version and base_version != self.config.config_version:
            res.fields.add(key="config_version", status=F.STATUS_REJECTED,
                           reason=f"stale base_config_version {base_version}, current {self.config.config_version}")
            res.config_version = self.config.config_version
            return res
        if patch.mode:
            self.config.mode = patch.mode
            res.fields.add(key="session.mode", status=F.STATUS_APPLIED,
                           effective=pb.Value(s="camera" if patch.mode == pb.SESSION_MODE_CAMERA else "ar"))
        for k, v in patch.session_params.items():
            ok = any(s.key == k for s in self.specs["session"])
            if ok:
                self.config.session_params[k].CopyFrom(v)
                res.fields.add(key=f"session.{k}", status=F.STATUS_APPLIED, effective=v)
            else:
                res.fields.add(key=f"session.{k}", status=F.STATUS_REJECTED, reason="unknown parameter")
        for ps in patch.streams:
            sc = next((s for s in self.config.streams if s.stream_id == ps.stream_id), None)
            if sc is None:
                res.fields.add(key=ps.stream_id, status=F.STATUS_REJECTED, reason="unknown stream")
                continue
            if ps.HasField("enabled"):
                sc.enabled = ps.enabled
                res.fields.add(key=f"{ps.stream_id}.enabled", status=F.STATUS_APPLIED, effective=pb.Value(b=ps.enabled))
            for k, v in ps.params.items():
                spec = next((s for s in self.specs[ps.stream_id] if s.key == k), None)
                fr = res.fields.add(key=f"{ps.stream_id}.{k}")
                if spec is None or spec.read_only:
                    fr.status, fr.reason = F.STATUS_REJECTED, "unknown parameter" if spec is None else "read only"
                    continue
                eff = pb.Value()
                eff.CopyFrom(v)
                fr.status = F.STATUS_APPLIED
                if spec.choices and v.s not in spec.choices:
                    fr.status, fr.reason = F.STATUS_REJECTED, "not a valid choice"
                    continue
                if spec.max > spec.min:
                    kind = v.WhichOneof("v")
                    x = getattr(v, kind)
                    clamped = min(max(x, spec.min), spec.max)
                    if clamped != x:
                        setattr(eff, kind, type(x)(clamped))
                        fr.status = F.STATUS_CLAMPED
                sc.params[k].CopyFrom(eff)
                fr.effective.CopyFrom(eff)
        self.config.config_version += 1
        res.config_version = self.config.config_version
        return res

    async def _control(self, ws) -> None:
        cid = None
        try:
            async for raw in ws:
                if self.mute:
                    continue
                busy = self.busy_until - asyncio.get_running_loop().time()
                if busy > 0:
                    await asyncio.sleep(busy + 0.05)   # answered once the change is applied and announced
                msg = pb.ControlMessage.FromString(raw)
                kind = msg.WhichOneof("body")
                reply = pb.ControlMessage(request_id=msg.request_id)
                if kind == "hello":
                    cid = self.next_client_id
                    self.next_client_id += 1
                    self.clients[cid] = {"ws": ws, "udp": (ws.remote_address[0], msg.hello.udp_port), "tcp": None,
                                         "name": msg.hello.client.name or f"client-{cid}"}
                    w = reply.welcome
                    w.device.CopyFrom(self.device_info())
                    w.capabilities.CopyFrom(self.capabilities())
                    w.protocol_version = PROTOCOL
                    w.tcp_port = self.tcp_port
                    w.client_id = cid
                    await ws.send(reply.SerializeToString())
                    await ws.send(pb.ControlMessage(session_state=self.session_state()).SerializeToString())
                    continue
                elif kind == "time_sync_ping":
                    self.time_sync_count += 1
                    t = self.device_time_ns()
                    reply.time_sync_pong.client_send_ns = msg.time_sync_ping.client_send_ns
                    reply.time_sync_pong.device_recv_ns = t
                    reply.time_sync_pong.device_send_ns = t
                elif kind == "get_capabilities":
                    reply.capabilities.CopyFrom(self.capabilities())
                elif kind == "get_config":
                    self.get_config_count += 1
                    reply.config.CopyFrom(self.config)
                elif kind == "set_config":
                    if self.lease_enabled and self.writer not in (None, cid):
                        reply.error.code = 409
                        reply.error.message = f"config lease held by client {self.writer}"
                        await ws.send(reply.SerializeToString())
                        continue
                    if self.lease_enabled:
                        self.writer = cid
                    reply.config_result.CopyFrom(self._apply(msg.set_config.patch, msg.set_config.base_config_version))
                    await ws.send(reply.SerializeToString())
                    if any(f.key == "config_version" for f in reply.config_result.fields):
                        continue   # stale request: nothing changed
                    if self.busy_while_applying and self.config_changed_delay > 0:
                        self.busy_until = asyncio.get_running_loop().time() + self.config_changed_delay
                        await asyncio.sleep(self.config_changed_delay)
                    if self.announce_config:
                        changed = pb.ControlMessage()
                        changed.config_changed.config.CopyFrom(self.config)
                        delay = 0.0 if self.busy_while_applying else self.config_changed_delay
                        asyncio.ensure_future(self._announce(changed.SerializeToString(), delay))
                    continue
                elif kind == "subscribe":
                    if msg.subscribe.unsubscribe:
                        self.unsubscribed.update(msg.subscribe.stream_ids)
                    else:
                        self.subscribed.append(list(msg.subscribe.stream_ids))
                        if not msg.subscribe.stream_ids or "rgb" in msg.subscribe.stream_ids:
                            # like the phone: a (new) video subscriber gets a keyframe right away
                            self.hold_keyframes = False
                            self.video_unit = 0
                    continue
                elif kind == "session_control":
                    # Refused while another client holds the write lease; a free lease is not taken.
                    if self.lease_enabled and self.writer not in (None, cid):
                        reply.error.code = 409
                        reply.error.message = f"session control refused: write lease held by client {self.writer}"
                        await ws.send(reply.SerializeToString())
                        continue
                    self.actions.append(msg.session_control.action)
                    if msg.session_control.action == pb.SessionControl.ACTION_START:
                        self.started.set()
                    elif msg.session_control.action == pb.SessionControl.ACTION_STOP:
                        self.started.clear()
                    if self.newer:
                        await ws.send(pb.ControlMessage().SerializeToString() + NEWER_CONTROL_BODY)
                    reply.session_state.CopyFrom(self.session_state())   # the acknowledgement (v8)
                else:
                    continue
                await ws.send(reply.SerializeToString())
        finally:
            self.clients.pop(cid, None)

    async def _announce(self, payload: bytes, delay: float) -> None:
        """ConfigChanged to every client; the phone sends it once the change has taken effect,
        which for a mode switch is seconds after the reply."""
        if delay > 0:
            await asyncio.sleep(delay)
        for c in list(self.clients.values()):
            try:
                await c["ws"].send(payload)
            except Exception:
                pass

    async def _status(self) -> None:
        """Like the phone's status timer: SessionState to every client whenever it has changed."""
        last = None
        while True:
            await asyncio.sleep(0.2)
            if self.mute or self.busy_until > asyncio.get_running_loop().time():
                continue
            state = self.session_state().SerializeToString()
            if state != last:
                last = state
                await self._announce(pb.ControlMessage(session_state=self.session_state()).SerializeToString(), 0.0)

    async def _tcp(self, reader, writer) -> None:
        try:
            cid = int.from_bytes(await reader.readexactly(4), "little")
            if cid in self.clients:
                self.clients[cid]["tcp"] = writer
            await reader.read()   # until the client closes
        except (Exception, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    async def _send(self, msg: pb.DataMessage | bytes, tcp: bool, udp_sock: socket.socket) -> None:
        payload = msg if isinstance(msg, bytes) else msg.SerializeToString()
        for c in list(self.clients.values()):
            try:
                if tcp:
                    if c["tcp"] is not None:
                        c["tcp"].write(len(payload).to_bytes(4, "little") + payload)
                        await c["tcp"].drain()
                elif c["udp"][1] and not self.no_udp:
                    udp_sock.sendto(payload, c["udp"])
            except Exception:
                pass

    async def _stream(self) -> None:
        """Sample i of each stream goes out in order; ~100 Hz IMU, 30 Hz video / depth."""
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        i = p = 0
        while True:
            if self.idle_health and not self.started.is_set():
                if not self.mute:
                    await self._send(health_sample(i // 50, self.device_time_ns(), self.session_state()), False, udp)
                await asyncio.sleep(0.5)
                continue
            await self.started.wait()
            if self.mute:
                await asyncio.sleep(0.05)
                continue
            t = self.device_time_ns()            # one sampling instant for everything sent in this round
            await self._send(imu_sample(i, t), False, udp)
            if i % 2 == 0 and not self.no_pose:
                await self._send(pose_sample(p, t), False, udp)   # (a pose not sent takes no sequence number)
                p += 1
            if i % 3 == 0:
                codec = self.video_codec
                if self.hold_keyframes and self.video_unit % 6 == 0:
                    self.video_unit += 1         # skip the keyframe
                await self._send(video_frame(i // 3, t, self.units[codec], codec, self.video_unit), True, udp)
                self.video_unit += 1
                await self._send(depth_frame(i // 3, t), True, udp)
            if i % 50 == 0:
                await self._send(health_sample(i // 50, t, self.session_state()), False, udp)
            if self.newer and i % 5 == 0:
                await self._send(NEWER_DATA, False, udp)
                await self._send(NEWER_DATA, True, udp)
                self.newer_sent += 1
            i += 1
            await asyncio.sleep(0.01)

    async def serve(self) -> None:
        self._stop = asyncio.Event()
        async with serve(self._control, "127.0.0.1", self.control_port):
            tcp = await asyncio.start_server(self._tcp, "127.0.0.1", self.tcp_port)
            tasks = [asyncio.create_task(self._stream()), asyncio.create_task(self._status())]
            await self._stop.wait()
            for task in tasks:
                task.cancel()
            tcp.close()
            for c in list(self.clients.values()):   # drop the data connections too
                if c["tcp"] is not None:
                    c["tcp"].close()
            await asyncio.sleep(0.1)

    # -- run in a background thread (tests) ------------------------------------------------

    def start_thread(self) -> "FakePhone":
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.call_soon(ready.set)
            try:
                self._loop.run_until_complete(self.serve())
            except Exception:
                pass

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        ready.wait(5)
        time.sleep(0.3)
        return self

    def stop_thread(self) -> None:
        if self._loop is not None and self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join(5)


if __name__ == "__main__":
    import sys

    phone = FakePhone(int(sys.argv[1]) if len(sys.argv) > 1 else 7420)
    print(f"fake phone on 127.0.0.1:{phone.control_port} (ctrl-c to stop)")
    asyncio.run(phone.serve())
