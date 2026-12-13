# Similar tools and how iMuninn compares

Several apps turn a phone into a sensor for a computer. This page puts iMuninn side by side with the ones we know, one use case at a time, so you can pick the right one quickly. In the tables the iMuninn column is highlighted, **bold** marks its strengths, and a dash means the project's own page does not list the feature.

Other projects are described as of December 2026; follow the links for their current state.

## iMuninn in one paragraph

iMuninn is a free, open-source (MIT / Apache-2.0) app for iPhone and Android plus receivers for Python, C++ and the browser, and a ROS 2 package. The phone is the server: it streams H.264 video with per-frame intrinsics, LiDAR and front TrueDepth depth (ARCore depth on Android), ARKit / ARCore 6-DoF pose, IMU, GPS, barometer and microphone audio over Wi‑Fi or a USB cable. Every camera and stream parameter can be changed from the PC. Recordings are MCAP files; live data opens in Rerun with one command.

## Where iMuninn stands out

- **iPhone and Android with one protocol.** The same Python, C++ and browser code receives from both.
- **Free and open source on both ends.** The app and the clients are MIT / Apache-2.0, with no in-app purchases and no accounts.
- **A camera you configure from code.** Lens, exposure, white balance, focus, resolution and bitrate are set from the PC, and every frame carries its intrinsics.
- **Full-rate data on one clock.** 60 fps H.264 at 1920×1440, 60 Hz LiDAR depth, 60 Hz pose and 100 Hz IMU run together without drops over USB.
- **Low, measured latency.** Over USB on an iPhone 17 Pro: IMU 2.6 ms, pose 39 ms, video 49 ms.
- **Wi‑Fi or USB over plain networking.** `pip install imuninn` is all the PC needs.
- **Three receivers and an open file format.** Python, C++ and the browser get the same messages; recordings are MCAP with the schema embedded and replay in Rerun.
- **A ROS 2 package.** `imuninn_ros` publishes video, depth, IMU and pose as standard topics and TF and exposes the phone's settings as ROS parameters, with C++ and Python nodes for Humble and Jazzy.

## RGB‑D and LiDAR streaming

iMuninn next to Record3D, ARVOS and Stray Scanner.

<div class="compare">

| | iMuninn | [Record3D](https://apps.apple.com/app/id1477716895) | [ARVOS](https://jaskirat1616.github.io/Arvos-sdk) | [Stray Scanner](https://apps.apple.com/app/id1557051662) |
| --- | --- | --- | --- | --- |
| Phones | **iPhone and Android** | iPhone, iPad | iPhone | iPhone with LiDAR |
| Price and source | **Free; app and clients open source** | Paid app; open-source client library | App Store app; open-source SDK | Free app |
| Live streaming | **Wi‑Fi and USB over plain networking** | USB through iTunes or usbmuxd; Wi‑Fi through WebRTC | Wi‑Fi | records on the phone |
| Depth | LiDAR at **60 Hz**, lossless; front TrueDepth | LiDAR; front TrueDepth | LiDAR point clouds at 5–10 fps | LiDAR |
| Video | **H.264 up to 1920×1440 at 60 fps, intrinsics on every frame** | RGB paired with the depth map | 1080p at 30 fps | RGB video |
| Pose and IMU | ARKit / ARCore pose at **60 Hz**, IMU at 100 Hz on iPhone and 400 Hz on a Pixel 10a | camera pose | ARKit pose at 30–60 Hz, IMU at 100–200 Hz | camera pose, IMU |
| Remote camera control | **lens, exposure, white balance, focus** | — | — | — |
| Receivers | Python, C++, browser | C++, Python, browser | Python, web studio | files copied off the phone |
| Recording | MCAP | .r3d; PLY, glTF, FBX and more | MCAP; KITTI, TUM, EuRoC export | video, PNG depth, CSV |

</div>

Also for offline capture: [Spectacular Rec](https://apps.apple.com/app/id6473188128) records video and IMU for Spectacular AI's mapping tools, and [AnySense](https://github.com/NYU-robot-learning/AnySense) is an open-source app for robot-learning data with external sensors over Bluetooth.

## Phone sensors in ROS 2

iMuninn next to Conduit, SensorStream and ros2-phone-sensors.

<div class="compare">

| | iMuninn | [Conduit](https://apps.apple.com/app/id6757171237) | [SensorStream](https://discourse.openrobotics.org/t/sensorstream-ios-app-use-your-iphone-as-a-sensor-platform/54577) | [ros2-phone-sensors](https://github.com/vtalpaert/ros2-phone-sensors) |
| --- | --- | --- | --- | --- |
| Phones | **iPhone and Android** | iPhone, iPad, Vision Pro | iPhone | any phone with a browser |
| Price and source | **Free; app and clients open source** | Free with in-app purchases; open-source wire library | App Store app | Open-source ROS 2 package |
| Into ROS 2 | **[`imuninn_ros` package](../guides/05-ros2.md), C++ and Python nodes on the PC** | native through `rmw_zenoh` | ROS 2 node on the PC | ROS 2 node serves a web page to the phone |
| Connection | **Wi‑Fi and USB** | Wi‑Fi | Wi‑Fi, USB | Wi‑Fi |
| Camera | **H.264 up to 1920×1440 at 60 fps** | 15 Hz | 1080p at 30 fps | two cameras |
| Depth | LiDAR at **60 Hz**; front TrueDepth | LiDAR at 10 Hz | 320×180 at 30 fps, point cloud | — |
| 6-DoF pose | **ARKit / ARCore at 60 Hz** | — | — | — |
| IMU | 100 Hz on iPhone, **400 Hz on a Pixel 10a** | 100 Hz | up to 100 Hz | from the browser |
| GPS and barometer | GPS, barometer | GPS, barometer, magnetometer | GPS | GPS |
| Outside ROS | **Python, C++, browser, MCAP** | — | — | — |

</div>

## Sensor logging

iMuninn next to Sensor Logger and SensorServer.

<div class="compare">

| | iMuninn | [Sensor Logger](https://apps.apple.com/app/id1531582925) | [SensorServer](https://github.com/umer0586/SensorServer) |
| --- | --- | --- | --- |
| Phones | iPhone and Android | iPhone and Android, Apple Watch | Android |
| Price and source | **Free; open source (MIT / Apache-2.0)** | Free with subscription tiers | Free; open source (GPL-3.0) |
| Live streaming | **Wi‑Fi and USB; UDP for IMU and pose, TCP for video** | HTTP push, MQTT | WebSocket over Wi‑Fi or USB |
| Camera and depth | **live H.264 video, LiDAR and TrueDepth depth** | camera images, video and depth | — |
| 6-DoF pose | **ARKit / ARCore at 60 Hz** | orientation | orientation |
| Sensors | IMU, GPS, barometer, microphone | accelerometer, gyroscope, magnetometer, barometer, GPS, microphone, pedometer, heart rate and more | every sensor on the phone, GPS, touch events |
| Clients | **Python, C++, browser** | your HTTP or MQTT endpoint | any WebSocket client |
| Recording | MCAP | CSV, JSON, Excel, KML, SQLite | — |

</div>

## Phone teleoperation

iMuninn next to LeRobot's phone teleoperation, teleop and TeleTool2.

<div class="compare">

| | iMuninn | [LeRobot phone teleop](https://huggingface.co/docs/lerobot/phone_teleop) | [teleop](https://github.com/SpesRobotics/teleop) | [TeleTool2](https://apps.apple.com/app/id6746180385) |
| --- | --- | --- | --- | --- |
| Phones | **iPhone and Android with one app** | iPhone through [HEBI Mobile I/O](https://apps.apple.com/app/id1385180764), Android through teleop | phones with WebXR (Android) | iPhone |
| Pose | ARKit / ARCore at 60 Hz | ARKit or WebXR | WebXR | ARKit |
| Video from the phone | **H.264 with intrinsics, plus depth** | — | — | — |
| Other inputs | **IMU, GPS, barometer and audio on the same clock** | buttons and sliders | on-screen move and gripper buttons | — |
| Robot side | your own IK and driver | IK and safety pipeline for LeRobot arms | xArm and ROS 2 interfaces | your own socket server |
| Recording | **MCAP with video, pose and IMU** | LeRobot datasets | — | — |
| Source | **open-source app and clients** | open-source library | open source (Apache-2.0) | App Store app |

</div>

## Which one to pick

- **3D video, point-cloud capture and export to PLY / glTF / FBX**: Record3D is built for that and has years of use in research code.
- **An offline RGB‑D scan to copy off the phone later**: Stray Scanner, or Spectacular Rec if you use Spectacular AI's mapping.
- **Topics in a ROS 2 graph**: Conduit publishes from the phone itself through `rmw_zenoh`, with nothing to run on the PC. SensorStream, ros2-phone-sensors and iMuninn (the [`imuninn_ros` package](../guides/05-ros2.md)) run a node on the PC.
- **Heart rate, smartwatch data and long-term logging to CSV**: Sensor Logger (iOS / Android). For every raw Android sensor over WebSocket, SensorServer.
- **Teleoperating a robot arm with ready-made inverse kinematics**: LeRobot's phone teleop (HEBI Mobile I/O on iOS, `teleop` on Android) includes the control pipeline.
- **A camera you can configure from code** (lens, exposure, white balance, focus, resolution, bitrate), with intrinsics on every frame, depth, pose, IMU, GPS and barometer on one clock, received in Python, C++ or a browser, over USB or Wi‑Fi, on iPhone and Android, with open-source code on both ends: that is what iMuninn is for.

## Questions people ask

**Is iMuninn free?** Yes. The app has no in-app purchases or accounts, and the source is MIT / Apache-2.0.

**Does it work without a LiDAR iPhone?** Yes. Video, pose, IMU, GPS and barometer work on any supported iPhone. Rear LiDAR depth needs a Pro model; front TrueDepth depth works on iPhones with Face ID. Android phones use ARCore depth.

**Does it work with ROS?** Yes, with ROS 2 (Humble and Jazzy). The `imuninn_ros` package publishes video, depth, IMU and pose as standard topics and TF, and exposes the phone's parameters as ROS parameters; see [iPhone sensors in ROS 2](../guides/05-ros2.md).

**Can I use it without Wi‑Fi?** Yes, plug in the USB cable and use the link-local address shown in the app.
