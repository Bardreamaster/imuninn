"""GPS (LocationSample) and barometer (BarometerSample) streams, protocol v9."""

import pytest

from imuninn.proto import imuninn_pb2 as pb


def _location(seq: int = 1) -> pb.LocationSample:
    s = pb.LocationSample(latitude_deg=44.4949, longitude_deg=11.3426, horizontal_accuracy_m=4.5,
                          utc_time_ns=1_800_000_000_000_000_000)
    s.header.CopyFrom(pb.Header(stream_id="gps", seq=seq, device_time_ns=seq * 1_000_000_000, protocol_version=9))
    s.altitude_m = 54.0
    return s


def test_optional_fields_say_not_reported():
    s = pb.LocationSample.FromString(_location().SerializeToString())
    assert s.HasField("altitude_m") and s.altitude_m == 54.0
    # speed 0 and "no speed" are different things: absent fields stay absent on the wire
    assert not s.HasField("speed_mps") and not s.HasField("course_deg") and not s.HasField("ellipsoidal_altitude_m")
    s.speed_mps = 0.0
    assert pb.LocationSample.FromString(s.SerializeToString()).HasField("speed_mps")


def test_data_message_envelope():
    from imuninn.mcap_io import as_data_message, body_field

    b = pb.BarometerSample(pressure_pa=101325.0, relative_altitude_m=-0.4)
    assert body_field(_location()) == "location" and body_field(b) == "barometer"
    m = pb.DataMessage.FromString(as_data_message(b).SerializeToString())
    assert m.WhichOneof("body") == "barometer" and m.barometer.pressure_pa == 101325.0


def test_old_client_skips_new_streams():
    """A v7 client has no field 9 / 10 in DataMessage: it must parse the message and see no body."""
    raw = pb.DataMessage(location=_location()).SerializeToString()
    assert raw[0] == (9 << 3) | 2   # field 9, length-delimited: unknown to older schemas, skipped by protobuf


def test_mcap_roundtrip(tmp_path):
    pytest.importorskip("mcap_protobuf")
    from imuninn.mcap_io import McapRecorder, replay, summary

    path = tmp_path / "gps.mcap"
    with McapRecorder(path) as rec:
        for i in range(3):
            rec.write(pb.DataMessage(location=_location(i)))
            b = pb.BarometerSample(pressure_pa=101325.0 - i, relative_altitude_m=0.1 * i)
            b.header.CopyFrom(pb.Header(stream_id="baro", seq=i, device_time_ns=i * 1_000_000_000))
            rec.write(pb.DataMessage(barometer=b))
    assert summary(path) == {"/gps": 3, "/baro": 3}
    got = list(replay(path))
    gps = [s for stream, s in got if stream == "gps"]
    baro = [s for stream, s in got if stream == "baro"]
    assert len(gps) == 3 and isinstance(gps[0], pb.LocationSample) and gps[0].HasField("altitude_m")
    assert len(baro) == 3 and isinstance(baro[2], pb.BarometerSample) and baro[2].pressure_pa == 101323.0
