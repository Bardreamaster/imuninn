"""Protocol v8 remote access against a fake phone: session state + acks, phone profiles, recordings."""

import asyncio
import socket

import pytest
from websockets.asyncio.server import serve

from imuninn import LeaseError, PhoneError
from imuninn.cli import format_session_state
from imuninn.client import PhoneClient
from imuninn.proto import imuninn_pb2 as pb


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakePhoneV8:
    """Implements the v8 control messages the way the phone does (names only, lease rules, chunks)."""

    def __init__(self, port: int, version: int = 8):
        self.port = port
        self.version = version
        self.state = pb.SessionState(mode="ar", tracking=pb.TRACKING_STATE_NOT_AVAILABLE)
        self.profiles: dict[str, bytes] = {"default": b""}
        self.recordings = {"20261204-100000.imuninn": bytes(range(256)) * 2000,   # 512000 bytes
                           "20261204-110000.imuninn": b"IMUNINN1"}
        self.active = ""
        self.writer_other = False  # pretend another client holds the lease
        self.config_version = 1
        self.socks = []

    async def __aenter__(self):
        self.server = await serve(self._control, "127.0.0.1", self.port).__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self.server.__aexit__(*exc)

    async def broadcast_state(self):
        for ws in self.socks:
            await ws.send(pb.ControlMessage(session_state=self.state).SerializeToString())

    def _refuse(self, reply) -> bool:
        if self.writer_other:
            reply.error.code = 409
            reply.error.message = "write lease held by other"
            return True
        return False

    async def _control(self, ws):
        self.socks.append(ws)
        async for raw in ws:
            msg = pb.ControlMessage.FromString(raw)
            kind = msg.WhichOneof("body")
            reply = pb.ControlMessage(request_id=msg.request_id)
            if kind == "hello":
                reply.welcome.device.device_name = "fake"
                reply.welcome.protocol_version = self.version
                reply.welcome.client_id = 3
                await ws.send(reply.SerializeToString())
                if self.version >= 8:
                    await ws.send(pb.ControlMessage(session_state=self.state).SerializeToString())
                continue
            if kind == "time_sync_ping":
                reply.time_sync_pong.client_send_ns = msg.time_sync_ping.client_send_ns
            elif kind == "session_control":
                if self.version < 8:
                    continue
                if not self._refuse(reply):
                    a = msg.session_control.action
                    if a == pb.SessionControl.ACTION_START:
                        self.state.session_running = self.state.previewing = True
                    elif a == pb.SessionControl.ACTION_STOP:
                        self.state.session_running = False
                    elif a == pb.SessionControl.ACTION_START_RECORDING:
                        self.active = "20261204-120000.imuninn"
                        self.recordings[self.active] = b"IMUNINN1"
                        self.state.recording, self.state.recording_file = True, self.active
                    elif a == pb.SessionControl.ACTION_STOP_RECORDING:
                        self.active = ""
                        self.state.recording = False
                    reply.session_state.CopyFrom(self.state)
                    await ws.send(reply.SerializeToString())
                    await self.broadcast_state()
                    continue
            elif kind == "list_profiles":
                reply.profile_list.names.extend(sorted(self.profiles))
            elif kind in ("save_profile", "apply_profile", "delete_profile"):
                name = getattr(msg, kind).name
                if "/" in name or not name:
                    reply.error.code, reply.error.message = 400, "invalid profile name"
                elif not self._refuse(reply):
                    if kind == "save_profile":
                        self.profiles[name] = b"cfg"
                        reply.profile_list.names.extend(sorted(self.profiles))
                    elif kind == "delete_profile":
                        self.profiles.pop(name, None)
                        reply.profile_list.names.extend(sorted(self.profiles))
                    elif name not in self.profiles:
                        reply.error.code, reply.error.message = 404, f"no profile named {name}"
                    else:
                        self.config_version += 1
                        reply.config_result.config_version = self.config_version
                        fr = reply.config_result.fields.add()
                        fr.key, fr.status = "imu.rate_hz", pb.ConfigResult.FieldResult.STATUS_APPLIED
            elif kind == "list_recordings":
                for name in sorted(self.recordings, reverse=True):
                    reply.recording_list.files.add(name=name, bytes=len(self.recordings[name]),
                                                   modified_unix_ms=1_765_000_000_000, active=name == self.active)
            elif kind == "read_recording":
                r = msg.read_recording
                if "/" in r.name or r.name not in self.recordings:
                    reply.error.code, reply.error.message = 404, f"no recording named {r.name}"
                elif r.name == self.active:
                    reply.error.code, reply.error.message = 409, "being recorded"
                else:
                    data = self.recordings[r.name]
                    n = min(r.length or 256 * 1024, 1024 * 1024)
                    off = min(r.offset, len(data))
                    c = reply.recording_chunk
                    c.name, c.offset, c.data, c.total_bytes = r.name, off, data[off:off + n], len(data)
                    c.eof = off + len(c.data) >= len(data)
            else:
                continue
            await ws.send(reply.SerializeToString())


async def _connect(port: int) -> PhoneClient:
    client = PhoneClient("127.0.0.1", port, name="t", data_transport="websocket")
    client.data_transport = "none"   # control channel only for these tests
    return await client.connect(subscribe_all=False, time_sync=False)


@pytest.mark.asyncio
async def test_session_state_after_welcome_and_acks():
    port = _free_port()
    async with FakePhoneV8(port) as phone:
        client = await _connect(port)
        events = []
        client.add_event_listener(events.append)
        await asyncio.sleep(0.05)
        assert client.session_state is not None and client.session_state.mode == "ar"
        st = await client.start()
        assert st.session_running and client.session_state.session_running
        st = await client.start_recording()
        assert st.recording and st.recording_file == "20261204-120000.imuninn"
        await asyncio.sleep(0.05)
        assert "session" in events
        assert "recording  on" in format_session_state(client.session_state)
        assert "clients" not in format_session_state(client.session_state)
        assert "clients    0" in format_session_state(client.session_state, verbose=True)
        phone.writer_other = True
        with pytest.raises(LeaseError):
            await client.stop()
        await client.close()


@pytest.mark.asyncio
async def test_old_phone_start_is_not_awaited():
    port = _free_port()
    async with FakePhoneV8(port, version=7):
        client = await _connect(port)
        assert await asyncio.wait_for(client.start(), 1.0) is None
        with pytest.raises(PhoneError):
            await client.list_recordings()
        await client.close()


@pytest.mark.asyncio
async def test_phone_profiles():
    port = _free_port()
    async with FakePhoneV8(port) as phone:
        client = await _connect(port)
        assert await client.phone_profiles() == ["default"]
        assert await client.save_phone_profile("lab") == ["default", "lab"]
        res = await client.apply_phone_profile("lab")
        assert res.config_version == 2 and res.fields[0].key == "imu.rate_hz"
        with pytest.raises(PhoneError) as e:
            await client.apply_phone_profile("nope")
        assert e.value.code == 404
        assert await client.delete_phone_profile("lab") == ["default"]
        phone.writer_other = True
        with pytest.raises(LeaseError):
            await client.save_phone_profile("x")
        await client.close()


@pytest.mark.asyncio
async def test_recordings_list_and_download(tmp_path):
    port = _free_port()
    async with FakePhoneV8(port) as phone:
        client = await _connect(port)
        files = await client.list_recordings()
        assert [f.name for f in files] == ["20261204-110000.imuninn", "20261204-100000.imuninn"]
        seen = []
        n = await client.download_recording("20261204-100000.imuninn", tmp_path / "a.imuninn",
                                            chunk=100_000, progress=lambda d, t: seen.append((d, t)))
        assert n == 512000 and (tmp_path / "a.imuninn").read_bytes() == phone.recordings["20261204-100000.imuninn"]
        assert len(seen) == 6 and seen[-1] == (512000, 512000)
        assert not (tmp_path / "a.imuninn.part").exists()
        with pytest.raises(PhoneError) as e:
            await client.download_recording("../etc/passwd", tmp_path / "x")
        assert e.value.code == 404
        await client.start_recording()
        assert any(f.active for f in await client.list_recordings())
        with pytest.raises(PhoneError) as e:
            await client.read_recording(phone.active)
        assert e.value.code == 409
        await client.close()


def test_cli_parses_v8_commands():
    from imuninn.cli import build_parser

    p = build_parser()
    assert p.parse_args(["status", "phone"]).cmd == "status"
    assert p.parse_args(["status", "-v"]).verbose
    a = p.parse_args(["session", "record"])
    assert a.action == "record" and a.target == ""
    a = p.parse_args(["recordings", "pull", "x.imuninn", "--latest", "-o", "out", "--target", "ph"])
    assert a.names == ["x.imuninn"] and a.latest and a.output == "out" and a.target == "ph"
    a = p.parse_args(["profile", "phone-apply", "lab"])
    assert a.pcmd == "phone-apply" and a.name == "lab"
