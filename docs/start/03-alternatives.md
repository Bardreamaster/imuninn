# 同类工具与 iMuninn 的对比

把手机变成电脑的传感器，这件事有不少 App 在做。这一页按使用场景把 iMuninn 和我们了解到的工具逐项放在一起，方便你尽快选对。表格里 iMuninn 一列做了高亮，**加粗**的是它的强项，短横线表示该项目自己的页面没有列出这项功能。

其他项目的信息截至 2026 年 12 月，最新情况见各自的链接。

## 一段话说明 iMuninn

iMuninn 是免费、开源（MIT / Apache-2.0）的 iPhone 和 Android App，配套 Python、C++ 和浏览器三种接收端，以及 ROS 2 包。手机是服务端：通过 Wi‑Fi 或 USB 线发送 H.264 视频（每帧带内参）、LiDAR 和前置 TrueDepth 深度（Android 上是 ARCore 深度）、ARKit / ARCore 6DoF 位姿、IMU、GPS、气压计和麦克风音频。相机和数据流的所有参数都可以在电脑上修改。录制格式是 MCAP，实时数据一条命令就能在 Rerun 里显示。

## iMuninn 的优势

- **iPhone 和 Android 用同一套协议。** 同一份 Python、C++ 和浏览器代码可以接收两种手机的数据。
- **两端都免费、开源。** App 和客户端都采用 MIT / Apache-2.0，没有内购，也不需要账号。
- **可以用代码配置的相机。** 镜头、曝光、白平衡、对焦、分辨率和码率都在电脑上设置，每帧都带内参。
- **全速率数据，同一个时钟。** USB 下 1920×1440 的 60 fps H.264、60 Hz LiDAR 深度、60 Hz 位姿和 100 Hz IMU 同时运行，零丢包。
- **延迟低，而且有实测数据。** iPhone 17 Pro 通过 USB：IMU 2.6 ms，位姿 39 ms，视频 49 ms。
- **Wi‑Fi 和 USB 都走普通网络。** 电脑上只需要 `pip install imuninn`。
- **三种接收端，开放的文件格式。** Python、C++ 和浏览器收到的是同样的消息；录制文件是内嵌 schema 的 MCAP，可以在 Rerun 里回放。
- **自带 ROS 2 包。** `imuninn_ros` 把视频、深度、IMU 和位姿发布成标准话题和 TF，并把手机参数变成 ROS 参数，有 C++ 和 Python 两种节点，支持 Humble 和 Jazzy。

## RGB‑D 与 LiDAR 传输

iMuninn 与 Record3D、ARVOS、Stray Scanner 的对照。

<div class="compare">

| | iMuninn | [Record3D](https://apps.apple.com/app/id1477716895) | [ARVOS](https://jaskirat1616.github.io/Arvos-sdk) | [Stray Scanner](https://apps.apple.com/app/id1557051662) |
| --- | --- | --- | --- | --- |
| 手机 | **iPhone 和 Android** | iPhone、iPad | iPhone | 带 LiDAR 的 iPhone |
| 价格和源码 | **免费；App 和客户端都开源** | App 付费；客户端库开源 | App Store 上架；SDK 开源 | App 免费 |
| 实时传输 | **Wi‑Fi 和 USB，走普通网络** | USB 需要 iTunes 或 usbmuxd；Wi‑Fi 走 WebRTC | Wi‑Fi | 录在手机上 |
| 深度 | LiDAR **60 Hz**，无损；前置 TrueDepth | LiDAR；前置 TrueDepth | LiDAR 点云，5 到 10 fps | LiDAR |
| 视频 | **H.264，最高 1920×1440、60 fps，每帧带内参** | 与深度图配对的 RGB | 1080p、30 fps | RGB 视频 |
| 位姿和 IMU | ARKit / ARCore 位姿 **60 Hz**，IMU 在 iPhone 上 100 Hz、Pixel 10a 上 400 Hz | 相机位姿 | ARKit 位姿 30 到 60 Hz，IMU 100 到 200 Hz | 相机位姿、IMU |
| 远程控制相机 | **镜头、曝光、白平衡、对焦** | — | — | — |
| 接收端 | Python、C++、浏览器 | C++、Python、浏览器 | Python、网页工作台 | 从手机拷出文件 |
| 录制格式 | MCAP | .r3d；PLY、glTF、FBX 等 | MCAP；可导出 KITTI、TUM、EuRoC | 视频、PNG 深度、CSV |

</div>

离线采集还有：[Spectacular Rec](https://apps.apple.com/app/id6473188128) 录视频和 IMU，供 Spectacular AI 的建图工具使用；[AnySense](https://github.com/NYU-robot-learning/AnySense) 是面向机器人学习数据的开源 App，可以通过蓝牙接外部传感器。

## 在 ROS 2 里使用手机传感器

iMuninn 与 Conduit、SensorStream、ros2-phone-sensors 的对照。

<div class="compare">

| | iMuninn | [Conduit](https://apps.apple.com/app/id6757171237) | [SensorStream](https://discourse.openrobotics.org/t/sensorstream-ios-app-use-your-iphone-as-a-sensor-platform/54577) | [ros2-phone-sensors](https://github.com/vtalpaert/ros2-phone-sensors) |
| --- | --- | --- | --- | --- |
| 手机 | **iPhone 和 Android** | iPhone、iPad、Vision Pro | iPhone | 任意带浏览器的手机 |
| 价格和源码 | **免费；App 和客户端都开源** | 免费，含内购；通信库开源 | App Store 上架 | 开源 ROS 2 包 |
| 接入 ROS 2 的方式 | **[`imuninn_ros` 包](../guides/05-ros2.md)，电脑端的 C++ 和 Python 节点** | 通过 `rmw_zenoh` 原生接入 | 电脑端的 ROS 2 节点 | ROS 2 节点给手机提供一个网页 |
| 连接 | **Wi‑Fi 和 USB** | Wi‑Fi | Wi‑Fi、USB | Wi‑Fi |
| 相机 | **H.264，最高 1920×1440、60 fps** | 15 Hz | 1080p、30 fps | 两颗摄像头 |
| 深度 | LiDAR **60 Hz**；前置 TrueDepth | LiDAR 10 Hz | 320×180、30 fps，带点云 | — |
| 6DoF 位姿 | **ARKit / ARCore，60 Hz** | — | — | — |
| IMU | iPhone 100 Hz，**Pixel 10a 400 Hz** | 100 Hz | 最高 100 Hz | 来自浏览器 |
| GPS 和气压计 | GPS、气压计 | GPS、气压计、磁力计 | GPS | GPS |
| ROS 之外 | **Python、C++、浏览器、MCAP** | — | — | — |

</div>

## 传感器记录

iMuninn 与 Sensor Logger、SensorServer 的对照。

<div class="compare">

| | iMuninn | [Sensor Logger](https://apps.apple.com/app/id1531582925) | [SensorServer](https://github.com/umer0586/SensorServer) |
| --- | --- | --- | --- |
| 手机 | iPhone 和 Android | iPhone 和 Android、Apple Watch | Android |
| 价格和源码 | **免费；开源（MIT / Apache-2.0）** | 免费，含订阅档位 | 免费；开源（GPL-3.0） |
| 实时传输 | **Wi‑Fi 和 USB；IMU 和位姿走 UDP，视频走 TCP** | HTTP 推送、MQTT | WebSocket，Wi‑Fi 或 USB |
| 相机和深度 | **实时 H.264 视频、LiDAR 和 TrueDepth 深度** | 相机图像、视频和深度 | — |
| 6DoF 位姿 | **ARKit / ARCore，60 Hz** | 姿态 | 姿态 |
| 传感器 | IMU、GPS、气压计、麦克风 | 加速度计、陀螺仪、磁力计、气压计、GPS、麦克风、计步、心率等 | 手机上的全部传感器、GPS、触摸事件 |
| 客户端 | **Python、C++、浏览器** | 你自己的 HTTP 或 MQTT 服务 | 任意 WebSocket 客户端 |
| 录制格式 | MCAP | CSV、JSON、Excel、KML、SQLite | — |

</div>

## 手机遥操作

iMuninn 与 LeRobot 手机遥操作、teleop、TeleTool2 的对照。

<div class="compare">

| | iMuninn | [LeRobot 手机遥操作](https://huggingface.co/docs/lerobot/phone_teleop) | [teleop](https://github.com/SpesRobotics/teleop) | [TeleTool2](https://apps.apple.com/app/id6746180385) |
| --- | --- | --- | --- | --- |
| 手机 | **iPhone 和 Android 用同一个 App** | iPhone 用 [HEBI Mobile I/O](https://apps.apple.com/app/id1385180764)，Android 用 teleop | 支持 WebXR 的手机（Android） | iPhone |
| 位姿 | ARKit / ARCore，60 Hz | ARKit 或 WebXR | WebXR | ARKit |
| 手机视频 | **带内参的 H.264，外加深度** | — | — | — |
| 其他输入 | **IMU、GPS、气压计和音频，同一个时钟** | 按钮和滑杆 | 屏幕上的移动和夹爪按钮 | — |
| 机器人一侧 | 你自己的逆运动学和驱动 | 面向 LeRobot 机械臂的逆运动学和安全流程 | xArm 和 ROS 2 接口 | 你自己的 socket 服务 |
| 录制 | **MCAP，含视频、位姿和 IMU** | LeRobot 数据集 | — | — |
| 源码 | **App 和客户端都开源** | 库开源 | 开源（Apache-2.0） | App Store 上架 |

</div>

## 怎么选

- **拍 3D 视频、点云，并导出 PLY / glTF / FBX**：Record3D 就是为此设计的，在研究代码里用了很多年。
- **离线扫一段 RGB‑D，之后再拷出来**：Stray Scanner；如果用 Spectacular AI 的建图工具，选 Spectacular Rec。
- **话题出现在 ROS 2 图里**：Conduit 由手机自己通过 `rmw_zenoh` 发布，电脑上什么都不用运行。SensorStream、ros2-phone-sensors 和 iMuninn（[`imuninn_ros` 包](../guides/05-ros2.md)）在电脑上运行一个节点。
- **心率、手表数据，长时间记录成 CSV**：Sensor Logger（iOS / Android）。想通过 WebSocket 拿到全部 Android 原始传感器，用 SensorServer。
- **带现成逆运动学的机械臂遥操作**：LeRobot 的手机遥操作（iOS 用 HEBI Mobile I/O，Android 用 `teleop`）包含了完整的控制流程。
- **一台可以用代码配置的相机**（镜头、曝光、白平衡、对焦、分辨率、码率），每帧带内参，深度、位姿、IMU、GPS 和气压计用同一个时钟，在 Python、C++ 或浏览器里接收，USB 和 Wi‑Fi 都行，iPhone 和 Android 都支持，两端代码都开源：这是 iMuninn 的定位。

## 常见问题

**iMuninn 免费吗？** 免费。App 没有内购，也不需要账号，源码采用 MIT / Apache-2.0。

**没有 LiDAR 的 iPhone 能用吗？** 能。视频、位姿、IMU、GPS 和气压计在所有支持的 iPhone 上都可用。后置 LiDAR 深度需要 Pro 机型；前置 TrueDepth 深度在带 Face ID 的 iPhone 上可用。Android 手机使用 ARCore 深度。

**能配合 ROS 用吗？** 能，支持 ROS 2（Humble 和 Jazzy）。`imuninn_ros` 包把视频、深度、IMU 和位姿发布成标准话题和 TF，并把手机参数变成 ROS 参数，见[在 ROS 2 里使用 iPhone 传感器](../guides/05-ros2.md)。

**没有 Wi‑Fi 能用吗？** 能。插上 USB 线，使用 App 里显示的链路本地地址。
