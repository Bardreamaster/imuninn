# 在 Python 里实时读取 iPhone LiDAR 深度

iPhone Pro（12 Pro 及以后）带有 LiDAR 激光雷达，每秒最多给出 60 帧带真实尺度的深度图。用 iMuninn 可以在 Python 里实时拿到它（NumPy 数组），同时拿到彩色视频、相机内参和手机的 6DoF 位姿。Wi‑Fi 或 USB 线都可以，电脑上只需要 `pip`。

## 需要准备

- 一台带 LiDAR 的 iPhone，装上免费的 [iMuninn App](https://apps.apple.com/app/id6832343388)
- 一台在同一网络里的电脑，或者用 USB 线连接
- Python 3.10 或更新版本

```bash
pip install "imuninn[all]"
imuninn list                    # 应该能看到手机
```

## 读取深度帧

```python
import imuninn

with imuninn.connect() as dev:                 # 找到的第一台手机
    dev.set("depth.enabled", True)
    dev.start()
    for frame in dev.iter("depth"):
        depth_mm, conf = imuninn.depth.decode(frame)   # uint16 (H, W)，毫米，0 = 无效
        metres = imuninn.depth.to_metres(depth_mm)     # float32，无效处为 NaN
        print(metres.shape, frame.intrinsics.fx)
```

每帧在传感器方向下是 256×192（ARKit 提供的尺寸；`decode` 默认会把图像转正），单位是沿光轴方向的毫米，每个像素带 0、1、2 三档置信度。数据用 LZ4 无损压缩，接收时自动解码。

## 生成点云

深度已经对齐到主摄，每帧自带内参。内参描述的是传感器原始方向的图像，所以反投影前解码时不要转正：

```python
import numpy as np

depth_mm, _ = imuninn.depth.decode(frame, upright=False)   # 传感器方向，与内参一致
z = imuninn.depth.to_metres(depth_mm)
k = frame.intrinsics
v, u = np.indices(z.shape)
pts_cam = np.stack([(u - k.cx) * z / k.fx, (v - k.cy) * z / k.fy, z], axis=-1).reshape(-1, 3)
pts_cam = pts_cam[np.isfinite(pts_cam[:, 2])]
```

想直接看带颜色、跟着手机位姿移动的点云，不用写代码：

```bash
imuninn rerun --start --depth --points
```

要自己把点变换到固定的世界坐标系，按[坐标系](../python/11-frames.md)里的方法和位姿流组合。

## 前置 TrueDepth 深度

带 Face ID 的 iPhone 正面还有一颗 TrueDepth 相机。在相机模式下选前置镜头，同一条 `depth` 数据流就来自它，最高 640×480、30 Hz：

```python
dev.set("session.mode", "camera")
dev.set("rgb.lens", "front")
dev.set("depth.enabled", True)
for frame in dev.iter("depth"):
    depth_mm, _ = imuninn.depth.decode(frame)      # frame.camera == "front"
```

尺寸、频率和带宽见[深度与 MCAP](../python/05-depth-mcap.md)。

## 把 RGB‑D 录成文件

```bash
imuninn record --start --depth -o scan.mcap     # Ctrl-C 结束
imuninn rerun --mcap scan.mcap                  # 回放
```

MCAP 文件里有视频、深度、位姿和 IMU 以及各自的时间戳，见[深度与 MCAP](../python/05-depth-mcap.md)。

## 注意事项

- 深度需要 AR 模式（默认模式）。打开深度会重启采集会话，大约 1 秒。
- LiDAR 在室内的量程大约 5 米；可以用置信度图筛选要保留的像素。
- 在 Android 上，同样的代码收到的是 ARCore 深度。见 [Android](../phone/02-android.md)。
- 想了解其他做法，见[同类工具](../start/03-alternatives.md)。
