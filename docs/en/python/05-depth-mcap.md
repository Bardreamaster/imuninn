# Depth and MCAP

Pro models send LiDAR depth; the PC records every stream as-is to MCAP, for replay and conversion.

## Depth stream

LiDAR depth is available in AR mode only (ARKit `sceneDepth`), off by default; for front TrueDepth depth in camera mode see the end of this section:

```python
dev.set("depth.enabled", True)       # restarts the capture session (about 1 s)
for f in dev.iter("depth"):
    depth_mm, conf = imuninn.depth.decode(f)     # uint16 (H, W) millimetres, 0 = invalid; uint8 confidence 0/1/2
    metres = imuninn.depth.to_metres(depth_mm)   # float32 metres, NaN where invalid
```

| parameter | type | notes |
| --- | --- | --- |
| `depth.enabled` | bool | on / off (restarts the session) |
| `depth.smoothed` | bool | ARKit's temporally smoothed depth (restarts the session) |
| `depth.compression` | `lz4` / `none` | lossless LZ4 (Apple Compression block format, decoded on the PC automatically) |
| `depth.rate_divisor` | 1–6 | send one frame in N |

Semantics:

- Resolution 256×192 (fixed by ARKit); `intrinsics` are scaled to it. Orientation matches RGB (`rotation_deg` = 90), and each frame corresponds to the `ar_pose` / `rgb` frame with the same timestamp.
- Depth is the distance along the optical axis (ARKit's definition) in millimetres; confidence 0 low, 1 medium, 2 high.
- Measured on iPhone 17 Pro: 60 Hz, about 54 KB per frame after LZ4 (96 KB raw + 48 KB confidence).

### Front TrueDepth depth (camera mode, v9, iPhone only)

iPhones with Face ID have a TrueDepth camera on the front. In camera mode, pick the front lens and turn `depth` on, and the depth stream comes from it:

```python
dev.set("session.mode", "camera")
dev.set("rgb.lens", "front")
dev.set("depth.enabled", True)
for f in dev.iter("depth"):
    assert f.camera == "front"
    depth_mm, _ = imuninn.depth.decode(f)        # no confidence plane
```

- It is the same `depth` stream and `DepthFrame`, with `camera` set to `"front"`. The depth map is registered to the front camera image and `intrinsics` are scaled to the depth map's size. Depth runs at 30 Hz (also when the video runs at 60 fps), and its size follows `rgb.camera_format` (measured on an iPhone 17 Pro):

  | `rgb.camera_format` | depth map | per frame (after LZ4) |
  | --- | --- | --- |
  | 640x480@60, 1920x1440@60 (4:3) | 640×480 | about 385 KB |
  | 1280x720@60, 1920x1080@30 (16:9, default) | 640×360 | about 290 KB |
  | 3840x2160@30 | 320×180 | about 76 KB |

  The depth map has the same orientation and mirror flag as the video (`rotation_deg` 90, `mirrored` false), and its intrinsics are the video intrinsics scaled down (at 1920×1080: video fx 1313, depth fx 437.7).
- There is no pose: camera mode does not run ARKit. It also cannot run together with the back lenses or LiDAR depth, because one capture session uses the cameras of one side only.
- `depth.smoothed` here means the system's depth filtering (fills holes and smooths over time): facing a ceiling about 1.5 m away, 100 % of the pixels were valid with it on and about 99 % with it off (invalid pixels are 0); off is noisier and a little smaller per frame (290 KB against 300 KB).
- Range: facing a ceiling, readings were between 0.8 and 5.3 m. Bandwidth: 640×360 is about 290 KB per frame, about 70 Mbit/s at 30 Hz, ten times LiDAR depth (256×192, about 33 KB per frame). Over USB both video and depth run at full rate. Measured on Wi-Fi (iPhone 17 Pro, 1080p30 video): with `depth.rate_divisor` 1, depth runs at 30 Hz and about 68 Mbit/s and the video lost 5 frames in 20 s; with 2, 15 Hz and about 35 Mbit/s; with 3, 10 Hz and about 22 Mbit/s, and the video keeps its full rate with both. On Wi-Fi set it to 2 or 3. Video and depth share one TCP connection and depth is never dropped, so when depth is too large the video drops non-key frames first.
- Android phones have no such sensor: there is no depth in camera mode.

## MCAP

```bash
imuninn record --start -o run1.mcap            # every subscribed stream, Ctrl-C to stop
imuninn record --start --depth --streams ar_pose,depth -o d.mcap
imuninn info run1.mcap                          # messages per topic
imuninn rerun --mcap run1.mcap                  # replay in Rerun
imuninn convert 20261103-153000.imuninn         # phone-side recording -> MCAP
```

The file holds the protocol messages themselves (the Protobuf schema is embedded, so any MCAP + Protobuf tool can read it):

| topic | message | notes |
| --- | --- | --- |
| `/device` `/capabilities` | DeviceInfo / Capabilities | one each at the start |
| `/config` | ConfigChanged | one at the start, then one per change; each sample's `header.config_version` points back to it |
| `/imu` `/ar_pose` `/rgb` `/depth` `/audio` | ImuSample / PoseSample / VideoFrame / DepthFrame / AudioChunk | `publish_time` = device clock, `log_time` = PC wall clock (device time + the offset measured at connect) |

Replay in Python:

```python
from imuninn.mcap_io import replay
for stream, sample in replay("run1.mcap", realtime=False):
    ...
```

Phone-side recordings (`.imuninn`) have no PC clock, so after conversion `log_time` = device clock.
