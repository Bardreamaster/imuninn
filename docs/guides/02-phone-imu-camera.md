# 把手机当作机器人的 IMU 和相机

一台手机里已经有一套小型传感器栈（sensor stack）：IMU、几颗支持自动对焦和手动曝光的摄像头、硬件视频编码器和 Wi‑Fi。iMuninn 把它们作为实时数据流发给你的程序，iPhone 或 Android 手机就成了机器人或采集设备上的相机和 IMU。

## 读取 IMU

```bash
pip install imuninn
```

```python
import imuninn

with imuninn.connect() as dev:
    dev.set("imu.rate_hz", 100)
    dev.start()
    for imu in dev.iter("imu"):
        t = dev.to_pc_time(imu.header.device_time_ns)   # 电脑时钟下的秒
        print(t, imu.accel, imu.gyro)                   # m/s²、rad/s
```

- 频率在 iPhone 上是 100 Hz，Android 取传感器的最高速率（Pixel 10a 为 400 Hz）。用 USB 线时，在 iPhone 17 Pro 上测得的单向延迟约 2.6 ms。
- 加速度计符合 REP 145：手机平放、屏幕朝上时 z 读数为 +9.81。iOS 和 Android 原生的符号相反，Python 包把它们统一了。
- `imu.raw = true` 会从系统融合后的数值切换到原始加速度计和陀螺仪。
- IMU 和位姿走 UDP，视频链路变慢不会拖慢它们。

## 读取相机

```python
from imuninn.video import H264Decoder      # pip install "imuninn[video]"

dec = H264Decoder()
with imuninn.connect() as dev:
    dev.start()
    for frame in dev.iter("rgb"):
        for img in dec.decode(frame):       # numpy (H, W, 3) RGB，已转正
            print(img.shape, frame.intrinsics.fx)
```

视频由手机的硬件编码器输出 H.264，30 到 60 fps，每帧都带针孔内参。在纯相机模式下可以选择镜头（广角、超广角、长焦、前置），并在电脑上控制曝光、ISO、白平衡、对焦、变焦和手电筒：

```python
dev.set("session.mode", "camera")
dev.set("rgb.lens", "ultra_wide")
dev.set("rgb.exposure_mode", "locked")
```

完整列表见[视频与相机参数](../python/04-video-camera.md)。

## GPS 和气压计

位置和气压是另外两条数据流，使用同一个时钟，iPhone 和 Android 都支持：

```python
dev.set("gps.enabled", True)
dev.set("baro.enabled", True)
for stream, s in dev.iter():
    if stream == "gps":
        print(s.latitude_deg, s.longitude_deg, s.horizontal_accuracy_m)
    elif stream == "baro":
        print(s.pressure_pa, s.relative_altitude_m)
```

字段和参数见 [GPS 与气压计](../python/12-gps-barometer.md)。

## 装到机器人上

- 内置了 30 款 iPhone 的镜头位置；`imuninn hardware export` 可以导出带相机、IMU 和 MagSafe 坐标系的 URDF、MJCF 或 glTF，见[坐标系](../python/11-frames.md)。
- 长时间运行时让 App 保持在前台，并给手机接上充电器。黑屏模式可以在屏幕变暗的情况下继续采集。
- 要最低延迟就用 USB 线；机器人需要移动时用 Wi‑Fi，网络良好时往返延迟约 8 ms。

## 时间与同步

同一台手机的所有数据都带同一个单调设备时钟，连接时会测量它和电脑时钟的偏移（USB 下误差约 1 ms，Wi‑Fi 下约 4 ms），所以 IMU、视频、位姿、GPS 和气压计可以直接按时间戳对齐。

## 相关页面

- 同时要深度：[在 Python 里实时读取 iPhone LiDAR 深度](01-iphone-lidar-python.md)
- 不要原始 IMU，直接要 6DoF 位姿：[用手机做遥操作](03-arkit-pose-teleop.md)
- ROS 2 话题：[在 ROS 2 里使用 iPhone 传感器](05-ros2.md)
- 其他传输手机传感器的 App：[同类工具](../start/03-alternatives.md)
