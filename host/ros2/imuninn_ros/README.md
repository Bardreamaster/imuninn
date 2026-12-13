# imuninn_ros

ROS 2 bridge for [iMuninn](https://imuninn.projects.weijinqi.com/en/): a phone's camera, LiDAR depth, IMU and ARKit / ARCore pose as standard ROS 2 topics, TF, services and parameters.

The package runs on the PC. The phone runs the normal iMuninn app and the protocol is unchanged, so the Python client, the C++ client and the browser viewer can stay connected next to it. There are two nodes with the same topics, services and parameters:

| Node | Wraps | Use it when |
| --- | --- | --- |
| `imuninn_node_py` | the Python client (`pip install imuninn`) | you want Bonjour discovery by device name, or a node that is easy to modify |
| `imuninn_node` | the C++ client in `host/cpp` | you want a node with no Python dependency at run time |

One node serves one phone. Run several nodes in different namespaces for several phones.

## Build

ROS 2 Humble (Ubuntu 22.04) or Jazzy (Ubuntu 24.04), installed as in the [ROS 2 installation guide](https://docs.ros.org/en/jazzy/Installation.html) together with `ros-dev-tools`, which brings colcon and rosdep. On a machine where rosdep has never been used, run `sudo rosdep init` and `rosdep update` once.

The package builds the C++ client and the protocol from the repository it sits in, so link it into a workspace instead of copying it out:

```bash
git clone https://github.com/Bardreamaster/imuninn.git ~/imuninn
mkdir -p ~/ros2_ws/src && ln -s ~/imuninn/host/ros2/imuninn_ros ~/ros2_ws/src/imuninn_ros
cd ~/ros2_ws
rosdep install --from-paths src --ignore-src -y
colcon build --packages-select imuninn_ros
source install/setup.bash
```

`rosdep` installs protobuf, LZ4, Zstandard and the FFmpeg libraries the C++ node links against. The build type is `Release` unless you pass another one. If the package was copied out of the repository, pass the repository root: `colcon build --cmake-args -DIMUNINN_ROOT=/path/to/imuninn`.

The Python node also needs the iMuninn Python client, which is on PyPI and not in rosdep. A virtual environment that still sees the ROS packages keeps it apart from the system Python:

```bash
sudo apt install python3-venv
python3 -m venv --system-site-packages ~/imuninn-venv
source ~/imuninn-venv/bin/activate        # in every terminal that runs the Python node
pip install "imuninn[video]"
```

Without the `video` extra the Python node still runs and only `image_raw` is off. The C++ node needs none of this.

## Run

Open the iMuninn app on the phone, with the phone on the same Wi‑Fi as the PC or connected to it with a USB cable. The app shows the phone's addresses.

The PC connects to the phone over TCP, and the phone sends IMU, pose and health data to the PC over UDP. Let incoming UDP from the phone through the PC's firewall (with ufw: `sudo ufw allow proto udp from 10.0.0.23`), and switch client isolation off on the Wi‑Fi router. If that data does not arrive while video and depth do, the node says so in its log and in `/diagnostics`.

```bash
ros2 launch imuninn_ros imuninn.launch.py host:=10.0.0.23             # Python node
ros2 launch imuninn_ros imuninn.launch.py host:=10.0.0.23 impl:=cpp   # C++ node
```

```bash
ros2 topic hz /phone/imu
ros2 topic echo /phone/pose --once
ros2 run tf2_ros tf2_echo world device
```

Launch arguments:

| Argument | Default | Meaning |
| --- | --- | --- |
| `host` | empty | phone address or `address:port`. The Python node also takes a Bonjour device name and, when empty, connects to the first phone it finds. The C++ node needs an address. |
| `port` | `7420` | control port, when `host` carries none |
| `impl` | `python` | `python` or `cpp` |
| `namespace` | `phone` | namespace of the topics and services |
| `frame_prefix` | empty | prefix of every TF frame, for example `phone1/` |
| `phone_model` | empty | for example `"iPhone 17 Pro"`: publish that model's URDF as `robot_description` through `robot_state_publisher` and take the camera and IMU frames from it (needs the Python client) |
| `params_file` | empty | YAML file with node parameters, see [`config/example.yaml`](config/example.yaml) |

Without a launch file: `ros2 run imuninn_ros imuninn_node --ros-args -r __ns:=/phone -p host:=10.0.0.23`.

## Topics

Names are relative to the node's namespace (`/phone` with the launch file).

| Topic | Type | Content |
| --- | --- | --- |
| `imu` | `sensor_msgs/Imu` | acceleration in m/s² and angular rate in rad/s in the `imu` frame, with the REP 145 sign (a phone at rest reads +9.81 on the axis that points up). Orientation is in `pose`; here it is left unset (`orientation_covariance[0]` is −1). |
| `mag` | `sensor_msgs/MagneticField` | tesla; only when the phone sends magnetometer values |
| `pose` | `geometry_msgs/PoseStamped` | pose of `device` in `world`, AR mode only; paused while the phone has no pose: AR tracking not available, on an Android phone also limited |
| `image/h264` | `sensor_msgs/CompressedImage` | the phone's H.264 video untouched (Annex B, `format` = `h264`), small enough to record |
| `image_raw` | `sensor_msgs/Image` | the same video decoded to `rgb8`; decoded only while something subscribes |
| `camera_info` | `sensor_msgs/CameraInfo` | intrinsics of each video frame as the phone reports them |
| `depth/image_raw` | `sensor_msgs/Image` | LiDAR depth, `16UC1` in millimetres, 0 = no value (REP 118) |
| `depth/confidence` | `sensor_msgs/Image` | `mono8`: 0 low, 1 medium, 2 high |
| `depth/camera_info` | `sensor_msgs/CameraInfo` | intrinsics of the depth image |
| `battery` | `sensor_msgs/BatteryState` | charge level and charging state |
| `/diagnostics` | `diagnostic_msgs/DiagnosticArray` | connection, AR tracking state, thermal state, rates measured on the phone, received and dropped counts per stream, seconds since the last data |

When the phone sends HEVC, the encoded video appears on `image/h265` (`format` = `h265`) instead. Foxglove plays both topics directly.

`image_raw` is uncompressed and large: 1920×1440 `rgb8` at 60 fps is about 500 MB/s. Subscribe to it with the default (reliable) QoS, which delivers every frame to a subscriber on the same machine; a best-effort (sensor-data) subscription loses most frames of this size in transport. For recording, for other machines and for Foxglove use `image/h264`. The image size and rate follow the phone's video settings, which are among the `phone.*` parameters.

The `/diagnostics` entry is OK while the phone's data arrives. It is WARN when the samples have stopped for a few seconds (`no data for 7 s`), when the phone's UDP data does not arrive, when AR tracking is limited and when the phone is hot, and ERROR while the phone is not connected.

Over Wi‑Fi the phone's samples reach the PC in bursts, up to 80 ms apart, which is 32 samples at 400 Hz. Give subscribers of `imu`, `mag` and `pose` a queue that holds a burst, for example `QoSProfile(depth=100)`, reliable or best effort. A queue of 5 (the sensor-data profile, which `ros2 topic hz` also uses) or 10 (the rclpy default) drops part of each burst at high rates, about 10 % at 400 Hz. `ros2 bag record` keeps every sample.

Images keep the sensor's native orientation (landscape), the same as in the other iMuninn clients, and `camera_info` and the camera frames describe exactly that image.

The depth image and its intrinsics go straight into `depth_image_proc` for a point cloud (`sudo apt install ros-$ROS_DISTRO-depth-image-proc`):

```bash
ros2 run depth_image_proc point_cloud_xyz_node --ros-args -r image_rect:=/phone/depth/image_raw -r camera_info:=/phone/depth/camera_info -r points:=/phone/depth/points
```

## TF frames

Frames follow the [iMuninn frame convention](https://imuninn.projects.weijinqi.com/en/python/frames/), which matches REP 103 and REP 105 naming habits:

| Frame | Meaning |
| --- | --- |
| `world` | where the AR session started; z up, gravity aligned |
| `device` | the phone body: origin at the centre of the display, x right, y up, z out of the screen |
| `imu` | the frame of the `imu` topic (same axes as `device`) |
| `cam_main_optical`, `cam_ultra_wide_optical`, `cam_telephoto_optical`, `cam_front_optical` | camera frames in the optical convention (z forward, x right, y down in the image) |
| `magsafe` | centre of the MagSafe ring on the back, for mounts |

`world → device` comes from the pose stream. `device → <the rest>` is static and comes from iMuninn's per-model dataset, which covers iPhone 12 and later; for any other phone, add the camera frames with your own static transforms. The same frames are in the URDF that `imuninn hardware export --format urdf` writes; `phone_model:=…` loads it for you.

When the phone is mounted on a robot that has its own TF tree, set `publish_tf` to `false` and attach `device` to the robot with a static transform (a frame can have only one parent). `pose` keeps publishing.

## Services

All are `std_srvs/Trigger`.

| Service | Effect |
| --- | --- |
| `start`, `stop` | start or stop capture on the phone |
| `start_recording`, `stop_recording` | record to an MCAP file on the phone |
| `time_sync` | measure the clock offset between phone and PC again; the answer holds the offset |

## Parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `host`, `port` | empty, `7420` | as in the launch file |
| `auto_start` | `true` | start capture after connecting |
| `stop_on_shutdown` | `false` | stop capture when the node exits (other clients may still be listening, so it is off by default) |
| `stamp_source` | `device` | `device`: the phone's capture time moved onto the PC clock with the measured offset; `receive`: arrival time on the PC |
| `time_sync_period` | `60.0` | measure the clock offset again every N seconds, which keeps stamps on the PC clock while the two clocks drift (a millisecond or two a minute); 0 = only on connect |
| `publish_tf` | `true` | broadcast `world → device` |
| `publish_static_tf` | `true` | broadcast the static frames; the launch file turns it off when `robot_state_publisher` does it |
| `frame_prefix` | empty | prefix of every frame name |
| `model` | empty | use this model's frames instead of the one the phone reports |
| `video.passthrough` | `true` | publish `image/h264` |
| `video.decode` | `true` | offer `image_raw` |
| `reconnect_period` | `2.0` | seconds between connection attempts |
| `watchdog_timeout` | `15.0` | reconnect when the phone stays silent this long; 0 = off |
| `client_name` | `imuninn_ros` | name shown on the phone |

### Phone parameters

After connecting, every parameter the phone offers becomes a ROS parameter: `phone.<stream>.<key>` and `phone.session.<key>`, the same keys as `imuninn config` and `dev.set()`. The description of each one carries its unit, range or choices.

```bash
ros2 param list /phone/imuninn
ros2 param describe /phone/imuninn phone.rgb.exposure_mode
ros2 param set /phone/imuninn phone.imu.rate_hz 50
ros2 param set /phone/imuninn phone.session.mode camera
```

The phone validates each change. A value outside what the phone supports is clamped: the node logs which value the phone set, and the parameter shows it. The supported range depends on the phone and is listed by `ros2 param describe`. A value the phone rejects makes `ros2 param set` fail with the phone's reason, and changes made on the phone or by another client show up in the ROS parameters. Values given at start-up (launch file, YAML, `-p`) are sent to the phone once connected; all others keep the phone's current setting.

Changing a parameter makes this node the phone's configuration owner until it disconnects (the iMuninn configuration lease). Other clients keep receiving data, but their changes are refused until the node exits or someone taps "take over" on the phone.

## Several phones

```bash
ros2 launch imuninn_ros imuninn.launch.py namespace:=left host:=10.0.0.23 frame_prefix:=left/
ros2 launch imuninn_ros imuninn.launch.py namespace:=right host:=10.0.0.24 frame_prefix:=right/
```

## Recording

```bash
ros2 bag record /phone/imu /phone/pose /phone/image/h264 /phone/camera_info /phone/depth/image_raw /phone/depth/camera_info /tf /tf_static
```

This records a ROS 2 bag of the live topics. Recordings made by the phone or by `imuninn record` are MCAP files with Protobuf messages, read by the iMuninn tools; see [Depth and MCAP](https://imuninn.projects.weijinqi.com/en/python/depth-mcap/).

## Tests

```bash
colcon test --packages-select imuninn_ros && colcon test-result --verbose
```

The Python tests run with the `python3` of the terminal that calls `colcon test`, so activate the virtual environment with the iMuninn client there first. Without the client the end-to-end tests of both nodes are skipped, not failed; `colcon test-result --all` shows skipped tests.

The tests need no phone: `test/fake_phone.py` speaks the protocol on localhost and both nodes bridge it. `python3 test/fake_phone.py` runs it on its own (port 7420), which is handy for trying the launch file.
