# Record a visual-inertial dataset with a phone (MCAP)

For SLAM and visual-inertial odometry experiments, robot-learning demonstrations or camera calibration, you often need synchronised video, IMU, pose and depth with intrinsics and timestamps. A phone gives all of them; iMuninn records them on your computer as one MCAP file that Python can read back without extra tools.

## Record

```bash
pip install "imuninn[all]"
imuninn record --start -o run1.mcap              # everything the phone is sending; Ctrl-C to stop
imuninn record --start --depth -o run2.mcap      # with LiDAR depth
imuninn record --start --gps --baro -o run3.mcap # with GPS and barometer
imuninn info run1.mcap                           # message counts per topic
```

| Topic | Content |
| --- | --- |
| `/rgb` | H.264 video, intrinsics and rotation on every frame |
| `/imu` | accelerometer and gyroscope, 100 Hz on iPhone, 400 Hz on a Pixel 10a |
| `/ar_pose` | ARKit / ARCore 6-DoF pose with tracking state, 60 Hz |
| `/depth` | depth in millimetres with confidence |
| `/gps`, `/baro` | location (WGS 84) and air pressure, when enabled |
| `/audio` | microphone PCM, when enabled |
| `/device`, `/capabilities`, `/config` | phone model and every setting in effect, including each change during the run |

Messages are stored exactly as the phone sent them, with the Protobuf schema embedded in the file, so any MCAP reader that understands Protobuf can open it.

## Fix the camera before recording

Auto exposure, auto white balance and autofocus change the image and the intrinsics from frame to frame. For calibration and SLAM datasets, lock them:

```python
dev.apply_profile("calibration")          # built-in preset
# or one by one
dev.set("rgb.exposure_mode", "locked")
dev.set("rgb.white_balance_mode", "locked")
dev.set("rgb.focus_mode", "locked")
```

Settings can be saved as a YAML profile and applied again later, so every session uses the same camera configuration; see [Concepts](../python/03-concepts.md).

## Read it back

```python
from imuninn.mcap_io import replay

for stream, sample in replay("run1.mcap"):
    if stream == "imu":
        print(sample.header.device_time_ns, sample.accel, sample.gyro)
```

```bash
imuninn rerun --mcap run1.mcap            # look at it in Rerun
imuninn to-rrd run1.mcap                  # convert to a Rerun .rrd file
imuninn export-audio run1.mcap            # microphone track as WAV
```

## Record on the phone instead

When no computer is nearby during capture, start a recording on the phone from a script (`dev.start_recording()` / `dev.stop_recording()`), copy the `.imuninn` file off later and run `imuninn convert` to get the same MCAP.

## Tips

- For feature-based methods, raise `rgb.bitrate_kbps` to keep more image detail.
- To convert to the EuRoC / TUM layouts, iterate over `replay()`. For a ROS 2 bag, run the `imuninn_ros` node and record with `ros2 bag record`; see [iPhone sensors in ROS 2](05-ros2.md).
- For offline scanning apps and other recorders, see [Similar tools](../start/03-alternatives.md).
