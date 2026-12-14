# iMuninn

[中文](README.zh-CN.md)

Turn your phone into a perception device for robots: camera (H.264), IMU, ARKit / ARCore pose with per-frame intrinsics and LiDAR depth, streamed live to a PC over Wi‑Fi or USB with a Protobuf protocol, and handed to robot programs, algorithms and data-collection pipelines through Python, C++, ROS 2 or a browser.

- iOS app: [App Store](https://apps.apple.com/app/id6832343388)
- Android app: APK on [GitHub Releases](https://github.com/Bardreamaster/imuninn/releases) (`imuninn-android-<version>.apk`; not on Google Play yet)
- Documentation: <https://imuninn.projects.weijinqi.com> ([English](https://imuninn.projects.weijinqi.com/en/)); sources in [`docs/`](docs/README.md)
- Python package: `pip install imuninn` ([`host/python`](host/python/README.md))
- Web viewer: <https://imuninn-webviewer.projects.weijinqi.com> (Safari connects directly; in Chrome / Edge run `imuninn web`)
- Guides: [iPhone LiDAR depth in Python](https://imuninn.projects.weijinqi.com/en/guides/iphone-lidar-python/), [phone as IMU and camera](https://imuninn.projects.weijinqi.com/en/guides/phone-imu-camera/), [phone teleoperation](https://imuninn.projects.weijinqi.com/en/guides/arkit-pose-teleop/), [dataset recording](https://imuninn.projects.weijinqi.com/en/guides/dataset-mcap/), [ROS 2](https://imuninn.projects.weijinqi.com/en/guides/ros2/)
- [How it compares](https://imuninn.projects.weijinqi.com/en/start/alternatives/) with Record3D, ROS 2 sensor apps and sensor loggers

## How it works

The phone is the server. It advertises `_imuninn._tcp` over Bonjour and listens for a control WebSocket (port 7420); receivers connect to it, several at once if needed. Pose, IMU and health arrive over UDP, video and depth over TCP, or everything over a second WebSocket for browsers. Every parameter is self-describing and can be changed remotely; the phone validates each change and reports whether it was applied, clamped or rejected.

| Stream | Content | Typical rate |
| --- | --- | --- |
| `ar_pose` | ARKit pose + camera intrinsics + tracking state | 60 Hz |
| `imu` | acceleration + angular rate | 100 Hz (iPhone); as fast as the sensors go on Android (400 Hz on a Pixel 10a) |
| `rgb` | H.264 video, intrinsics on every frame | 30–60 fps |
| `depth` | LiDAR depth 256×192, millimetres + confidence, LZ4 | 60 Hz |
| `health` | thermal state, battery, phone-side rates | 0.2–5 Hz |

## Quick start

```python
import imuninn

with imuninn.connect() as dev:          # first phone found; or a name / IP / "ip:port"
    dev.start()
    for pose in dev.iter("ar_pose"):
        print(pose.world_pos_device, pose.intrinsics.fx)
```

```bash
imuninn list                  # phones on the LAN
imuninn rerun --start         # live view in Rerun (pip install "imuninn[rerun]")
imuninn record -o run1.mcap   # record every stream to MCAP (pip install "imuninn[mcap]")
imuninn web                   # browser viewer at http://localhost:7430
```

## Repository layout

```
protocol/   imuninn.proto, protocol spec, VERSION (single source of truth)
mobile/     Expo app; the native data path lives in modules/muninn-core/
host/       PC side: python/ (PyPI package imuninn: client API, CLI, MCP server), cpp/, web/ (browser viewer),
            ros2/ (ROS 2 package imuninn_ros)
tools/      code and docs generation, latency / bandwidth benchmarks
docs/       documentation sources; site/ is the Astro Starlight site
```

## Building from source

- iOS app: macOS with Xcode, Node ≥ 20. Development builds only (no Expo Go):

  ```bash
  cd mobile && npm install && npx expo run:ios --device
  ```

- Python package: Python ≥ 3.10, [uv](https://docs.astral.sh/uv/) recommended. The protobuf bindings are committed, so `protoc` is only needed after editing `protocol/imuninn.proto` (`tools/gen-proto.sh`).

  ```bash
  cd host/python && uv venv && uv pip install -e ".[all,dev]" && imuninn list
  ```

- C++ client: CMake + protobuf, see [`docs/cpp`](docs/cpp/01-cpp-client.md).

- ROS 2 package: Humble or Jazzy, built with colcon, see [`host/ros2/imuninn_ros`](host/ros2/imuninn_ros/README.md).

## License

Dual-licensed under `MIT OR Apache-2.0` (`LICENSE-MIT`, `LICENSE-APACHE`). GPL components are not allowed in dependencies.
