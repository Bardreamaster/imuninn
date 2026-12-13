# Use a phone as an IMU and camera for a robot

A phone already contains the parts of a small perception rig: an IMU, several cameras with autofocus and manual exposure, a hardware video encoder and Wi‑Fi. iMuninn sends them to your program as live streams, so an iPhone or an Android phone becomes the camera and IMU of your robot or data-collection rig.

## Read the IMU

```bash
pip install imuninn
```

```python
import imuninn

with imuninn.connect() as dev:
    dev.set("imu.rate_hz", 100)
    dev.start()
    for imu in dev.iter("imu"):
        t = dev.to_pc_time(imu.header.device_time_ns)   # seconds on the PC clock
        print(t, imu.accel, imu.gyro)                   # m/s², rad/s
```

- The rate is 100 Hz on iPhone; on Android it goes as fast as the phone's sensors (400 Hz on a Pixel 10a). Over a USB cable the measured one-way latency on an iPhone 17 Pro is about 2.6 ms.
- The accelerometer follows REP 145: with the phone flat and the screen up, z reads +9.81. iOS and Android report opposite signs natively; the Python package makes them the same.
- `imu.raw = true` switches from the system's fused values to the raw accelerometer and gyroscope.
- IMU and pose travel over UDP, so a slow video link never delays them.

## Read the camera

```python
from imuninn.video import H264Decoder      # pip install "imuninn[video]"

dec = H264Decoder()
with imuninn.connect() as dev:
    dev.start()
    for frame in dev.iter("rgb"):
        for img in dec.decode(frame):       # numpy (H, W, 3) RGB, upright
            print(img.shape, frame.intrinsics.fx)
```

Video is H.264 from the phone's hardware encoder, 30 to 60 fps, with the pinhole intrinsics attached to every frame. In camera mode you choose the lens (wide, ultra-wide, telephoto, front) and control exposure, ISO, white balance, focus, zoom and the torch from the PC:

```python
dev.set("session.mode", "camera")
dev.set("rgb.lens", "ultra_wide")
dev.set("rgb.exposure_mode", "locked")
```

The full list is in [Video and camera parameters](../python/04-video-camera.md).

## GPS and barometer

Location and air pressure are two more streams on the same clock, on iPhone and Android:

```python
dev.set("gps.enabled", True)
dev.set("baro.enabled", True)
for stream, s in dev.iter():
    if stream == "gps":
        print(s.latitude_deg, s.longitude_deg, s.horizontal_accuracy_m)
    elif stream == "baro":
        print(s.pressure_pa, s.relative_altitude_m)
```

Fields and parameters are in [GPS and barometer](../python/12-gps-barometer.md).

## Mount it on the robot

- The lens positions of 30 iPhone models are built in; `imuninn hardware export` writes URDF, MJCF or glTF with the camera, IMU and MagSafe frames, see [Coordinate frames](../python/11-frames.md).
- Keep the app in the foreground and the phone on a charger for long runs. Black-screen mode keeps capturing with the display dark.
- For the lowest latency, use the USB cable; for a moving robot, Wi‑Fi works with about 8 ms round trip on a good network.

## Time and synchronisation

Every sample from one phone carries the same monotonic device clock, and the offset to the PC clock is measured at connect (about 1 ms error over USB, 4 ms over Wi‑Fi), so IMU, video, pose, GPS and barometer line up by timestamp.

## Related

- Depth as well: [Stream iPhone LiDAR depth to Python](01-iphone-lidar-python.md)
- A ready-made 6-DoF pose instead of raw IMU: [Phone teleoperation](03-arkit-pose-teleop.md)
- ROS 2 topics: [iPhone sensors in ROS 2](05-ros2.md)
- Other apps that stream phone sensors: [Similar tools](../start/03-alternatives.md)
