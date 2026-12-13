# 深度与 MCAP

Pro 机型发 LiDAR 深度；PC 端把所有流原样录成 MCAP，可回放、可转换。

## 深度流

LiDAR 深度只在 AR 模式下可用（ARKit 的 `sceneDepth`），默认关闭；相机模式下的前置 TrueDepth 深度见本节末尾：

```python
dev.set("depth.enabled", True)       # 重启采集会话（约 1 s）
for f in dev.iter("depth"):
    depth_mm, conf = imuninn.depth.decode(f)     # uint16 (H, W) 毫米，0 = 无效；uint8 置信度 0/1/2
    metres = imuninn.depth.to_metres(depth_mm)   # float32 米，无效处为 NaN
```

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `depth.enabled` | bool | 开关（重启会话） |
| `depth.smoothed` | bool | 用 ARKit 时域平滑后的深度（重启会话） |
| `depth.compression` | `lz4` / `none` | LZ4 无损（Apple Compression 分块格式，PC 端自动解） |
| `depth.rate_divisor` | 1–6 | 每 N 帧发一帧 |

数据语义：
- 分辨率 256×192（ARKit 固定），`intrinsics` 已按比例缩放到这个分辨率；方向与 RGB 相同（`rotation_deg` = 90），和同一时间戳的 `ar_pose` / `rgb` 帧对应。
- 深度是沿光轴的距离（ARKit 定义），单位毫米；置信度 0 低、1 中、2 高。
- 实测 iPhone 17 Pro：60 Hz，LZ4 后约 54 KB/帧（原始 96 KB + 48 KB 置信度）。

### 前置 TrueDepth 深度（相机模式，v9，仅 iPhone）

有 Face ID 的 iPhone 前面有一颗 TrueDepth 相机。相机模式下选前置镜头并打开 `depth`，深度流就来自它：

```python
dev.set("session.mode", "camera")
dev.set("rgb.lens", "front")
dev.set("depth.enabled", True)
for f in dev.iter("depth"):
    assert f.camera == "front"
    depth_mm, _ = imuninn.depth.decode(f)        # 没有置信度平面
```

- 用的还是 `depth` 流和 `DepthFrame`，`camera` 是 `"front"`，深度图和前置镜头的画面对齐，`intrinsics` 已缩放到深度图的分辨率。深度固定 30 Hz（视频 60 fps 时也是 30 Hz），分辨率跟着 `rgb.camera_format` 走（iPhone 17 Pro 实测）：

  | `rgb.camera_format` | 深度图 | 每帧（LZ4 后） |
  | --- | --- | --- |
  | 640x480@60、1920x1440@60（4:3） | 640×480 | 约 385 KB |
  | 1280x720@60、1920x1080@30（16:9，默认） | 640×360 | 约 290 KB |
  | 3840x2160@30 | 320×180 | 约 76 KB |

  深度图的方向和镜像标记与视频一致（`rotation_deg` 90，`mirrored` false），内参正好是视频内参按比例缩小（1920×1080 时视频 fx 1313，深度 fx 437.7）。
- 没有位姿：相机模式不跑 ARKit。它也不能和后置镜头、LiDAR 深度同时开，一个采集会话只能用一侧的相机。
- `depth.smoothed` 在这里对应系统的深度滤波（补洞并做时域平滑）：对着约 1.5 m 外的天花板，打开时 100% 像素有效，关掉时约 99% 有效（无效像素为 0），关掉时噪声更大、每帧稍小（290 KB 对 300 KB）。
- 量程：对着天花板实测，读数在 0.8–5.3 m 之间。带宽：640×360 每帧约 290 KB，30 Hz 约 70 Mbit/s，比 LiDAR 深度（256×192，约 33 KB/帧）大一个数量级；USB 有线时视频和深度都满帧。Wi-Fi 实测（iPhone 17 Pro，1080p30 视频）：`depth.rate_divisor` 为 1 时深度 30 Hz、约 68 Mbit/s，视频 20 秒丢 5 帧；为 2 时 15 Hz、约 35 Mbit/s，为 3 时 10 Hz、约 22 Mbit/s，视频都满帧。Wi-Fi 上建议设为 2 或 3。视频和深度共用一条 TCP，深度不丢帧，深度太大时视频会先丢非关键帧。
- Android 手机没有对应的传感器，相机模式下没有深度。

## MCAP

```bash
imuninn record --start -o run1.mcap            # 录所有订阅的流，Ctrl-C 停
imuninn record --start --depth --streams ar_pose,depth -o d.mcap
imuninn info run1.mcap                          # 每个 topic 的消息数
imuninn rerun --mcap run1.mcap                  # 回放到 Rerun
imuninn convert 20261103-153000.imuninn         # 手机本机录制 → MCAP
```

文件内容就是协议消息本身（protobuf schema 写在文件里，任何支持 MCAP + Protobuf 的工具都能读）：

| topic | 消息 | 备注 |
| --- | --- | --- |
| `/device` `/capabilities` | DeviceInfo / Capabilities | 文件头各一条 |
| `/config` | ConfigChanged | 开始时一条，之后每次参数变化一条；每条数据的 `header.config_version` 可对回去 |
| `/imu` `/ar_pose` `/rgb` `/depth` `/audio` `/gps` `/baro` | ImuSample / PoseSample / VideoFrame / DepthFrame / AudioChunk / LocationSample / BarometerSample | `publish_time` = 设备时钟，`log_time` = PC 墙钟（设备时间 + 握手时的偏移） |

Python 里回放：

```python
from imuninn.mcap_io import replay
for stream, sample in replay("run1.mcap", realtime=False):
    ...
```

手机本机录制（`.imuninn`）没有 PC 时钟，转换后 `log_time` = 设备时钟。
