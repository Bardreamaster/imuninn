// Per-page <meta name="description"> for search results and link previews, keyed by site slug.
// sync-docs.mjs writes these into each page's frontmatter. zh is used for the root locale and
// en for /en/ (English translations and the generated English pages copied into both locales).
// Pages missing here fall back to the site-wide description in astro.config.mjs.
// Landing page <title> and description (zh for /, en for /en/). The title is followed by " | iMuninn".
export const HOME = {
  zh: {
    title: "把手机变成机器人的感知终端：iPhone / Android 传感器 App",
    description: "免费开源的 App：把手机的相机、LiDAR 深度、IMU、GPS 和 ARKit / ARCore 位姿通过 Wi‑Fi 或 USB 实时传到 Python、C++ 和浏览器，录成 MCAP，在 Rerun 里查看。",
  },
  en: {
    title: "Turn your phone into a perception device for robots",
    description: "Free, open-source app that streams a phone's camera, LiDAR depth, IMU, GPS and ARKit / ARCore pose to Python, C++ or a browser over Wi‑Fi or USB. Record MCAP, view in Rerun.",
  },
};

// Short sidebar labels (zh for the root locale, en for /en/) for pages whose title is written as a
// search phrase and would wrap in the sidebar. Pages not listed use their title.
export const NAV_LABELS = {
  "start/alternatives": { zh: "同类工具对比", en: "Similar tools" },
  "guides/iphone-lidar-python": { zh: "iPhone LiDAR 到 Python", en: "iPhone LiDAR to Python" },
  "guides/phone-imu-camera": { zh: "手机当 IMU 和相机", en: "Phone as IMU and camera" },
  "guides/arkit-pose-teleop": { zh: "手机遥操作", en: "Phone teleoperation" },
  "guides/dataset-mcap": { zh: "采集数据集", en: "Record a dataset" },
  "guides/ros2": { zh: "ROS 2", en: "ROS 2" },
};

export const DESCRIPTIONS = {
  "start/overview": {
    zh: "iMuninn 把手机（iPhone 或 Android）变成机器人的感知终端：相机 H.264、IMU、ARKit 6DoF 位姿和 LiDAR 深度，通过 Wi‑Fi 或 USB 发到 Python、浏览器或 C++。",
    en: "iMuninn turns your phone (iPhone or Android) into a perception device for robots: H.264 camera, IMU, ARKit 6-DoF pose and LiDAR depth over Wi-Fi or USB, received in Python, a browser or C++.",
  },
  "start/install-and-connect": {
    zh: "在 iPhone 上装 iMuninn App，在电脑上装接收端，通过 Wi-Fi 或 USB 线连接，第一次看到相机画面、位姿和 IMU 数据。",
    en: "Install the iMuninn app on the iPhone and a receiver on the PC, connect over Wi-Fi or a USB cable, and see the first video, pose and IMU data.",
  },
  "start/alternatives": {
    zh: "iMuninn 与 Record3D、Stray Scanner、Conduit、SensorStream、Sensor Logger、ARVOS 等手机传感器 App 的如实对比：平台、实时传输、数据、电脑端接口和许可，以及各自适合的场景。",
    en: "A fair comparison of iMuninn with Record3D, Stray Scanner, Conduit, SensorStream, Sensor Logger, ARVOS and other phone-sensor apps: platforms, live streaming, data, PC-side APIs and licences, and when to pick each.",
  },
  "guides/iphone-lidar-python": {
    zh: "用 pip 安装 imuninn，通过 Wi‑Fi 或 USB 在 Python 里实时读取 iPhone LiDAR 和前置 TrueDepth 深度图（NumPy，毫米，带内参），生成点云并录成 MCAP。",
    en: "Read iPhone LiDAR and front TrueDepth depth live in Python over Wi‑Fi or USB: pip install imuninn, get NumPy depth maps in millimetres with intrinsics, build point clouds, record RGB‑D to MCAP.",
  },
  "guides/phone-imu-camera": {
    zh: "把 iPhone 或 Android 手机当作机器人的 IMU 和相机：100 到 400 Hz 的加速度计和陀螺仪、带内参的 H.264 视频、GPS 和气压计实时传到 Python，镜头、曝光和对焦可远程控制。",
    en: "Use an iPhone or Android phone as an IMU and camera for a robot: accelerometer and gyroscope at 100 to 400 Hz, H.264 video with intrinsics, GPS and barometer streamed to Python, with remote lens, exposure and focus control.",
  },
  "guides/arkit-pose-teleop": {
    zh: "用手机做机器人遥操作：以 60 Hz 把 ARKit / ARCore 的 6DoF 位姿传到 Python，附带离合的相对运动示例、延迟数据和示教数据录制方法。",
    en: "Teleoperate a robot with a phone: stream ARKit / ARCore 6-DoF pose to Python at 60 Hz, with a clutch-based relative-motion example, latency figures and demonstration recording.",
  },
  "guides/dataset-mcap": {
    zh: "用手机采集 SLAM / VIO 和机器人学习数据集：时间同步的视频、IMU、位姿和 LiDAR 深度连同内参录成一个 MCAP 文件，用 Python 或 Rerun 回放。",
    en: "Record SLAM / VIO and robot-learning datasets with a phone: time-aligned video, IMU, pose and LiDAR depth with intrinsics in one MCAP file, replayed in Python or Rerun.",
  },
  "guides/ros2": {
    zh: "imuninn_ros：把 iPhone 的相机、LiDAR 深度、IMU 和 ARKit 位姿发布成 ROS 2 话题和 TF 的开源包，C++ 和 Python 节点，手机参数映射为 ROS 参数，支持 Humble 和 Jazzy。",
    en: "imuninn_ros, an open-source ROS 2 package: an iPhone's camera, LiDAR depth, IMU and ARKit pose as ROS 2 topics and TF, phone settings as ROS parameters. C++ and Python nodes for Humble and Jazzy.",
  },
  "python/install": {
    zh: "用 pip 或 uv 安装 imuninn Python 包，以及视频解码、MCAP、Rerun、MCP server 等可选依赖。",
    en: "Install the imuninn Python package with pip or uv, plus optional extras for H.264 video decoding, MCAP recording, Rerun and the MCP server.",
  },
  "python/quickstart": {
    zh: "五行 Python 代码连上 iPhone，拿到 ARKit 位姿、IMU、视频和深度；全部是同步 API，不需要 asyncio。",
    en: "Connect to an iPhone and read ARKit pose, IMU, video and depth in five lines of Python. The API is synchronous, no asyncio needed.",
  },
  "python/concepts": {
    zh: "imuninn 的核心概念：数据流与传输方式、可远程修改的参数、YAML 预设、控制租约，以及时间戳和时钟同步。",
    en: "Core concepts of imuninn: streams and their transports, remotely editable parameters, YAML profiles, the control lease, and timestamps and clock sync.",
  },
  "python/video-camera": {
    zh: "从 iPhone 实时接收 H.264 视频并解码成 NumPy；在纯相机模式下切换广角、超广角、长焦镜头，调曝光、白平衡和对焦。",
    en: "Stream H.264 video from an iPhone and decode it to NumPy; in camera mode switch between wide, ultra-wide and telephoto lenses and set exposure, white balance and focus.",
  },
  "python/depth-mcap": {
    zh: "接收 iPhone Pro 的 LiDAR 深度图（毫米与置信度），把所有数据流录成 MCAP，并回放或转换。",
    en: "Receive LiDAR depth maps (millimetres and confidence) from an iPhone Pro, record every stream to MCAP, and replay or convert the recordings.",
  },
  "python/rerun": {
    zh: "用一条命令把 iPhone 的视频、位姿、IMU 和 LiDAR 点云实时显示在 Rerun Viewer 中，支持多台手机和 MCAP 回放。",
    en: "Show an iPhone's video, pose, IMU and LiDAR point cloud live in the Rerun Viewer with one command, with several phones at once or from an MCAP recording.",
  },
  "python/cli": {
    zh: "imuninn command-line reference: list, watch, rerun, record, convert, web, info and profile.",
    en: "Command-line reference for imuninn: list, watch, rerun, record, convert, web, info and profile, with every option.",
  },
  "python/api": {
    zh: "imuninn Python API reference generated from the docstrings: connect(), Device, discovery, video, depth, MCAP and more.",
    en: "Python API reference for imuninn, generated from the docstrings: connect(), Device, discovery, video, depth, MCAP and more.",
  },
  "python/advanced": {
    zh: "imuninn 进阶用法：自己管理 asyncio 事件循环的 PhoneClient、浏览器同款 WebSocket 传输，以及给 AI agent 用的 MCP server。",
    en: "Advanced imuninn: the asyncio PhoneClient for your own event loop, the WebSocket transport used by browsers, and the MCP server for AI agents.",
  },
  "python/audio": {
    zh: "把手机麦克风作为 PCM 音频流实时传到 Python：采样率、格式和处理模式可选，时间戳与视频、IMU 使用同一个设备时钟。",
    en: "Stream the phone's microphone to Python as PCM audio with selectable sample rate, format and processing; timestamps share the device clock with video and IMU.",
  },
  "python/frames": {
    zh: "iMuninn 的统一坐标系：z 朝上的 world、device、OpenCV 相机光学系和 REP 145 的 IMU 符号；30 款 iPhone 的镜头位置常量，可导出 URDF、MJCF 和 glTF。",
    en: "iMuninn's unified coordinate frames: z-up world, device, OpenCV camera optical frames and the REP 145 IMU sign; camera positions for 30 iPhone models, with URDF, MJCF and glTF export.",
  },
  "web/web-viewer": {
    zh: "在浏览器里直接查看 iPhone 的视频、深度、3D 位姿轨迹和 IMU 曲线，无需安装；也可以离线回放 MCAP 文件。",
    en: "View an iPhone's video, depth, 3D pose trajectory and IMU plots in a browser with nothing to install, or replay an MCAP file offline.",
  },
  "cpp/cpp-client": {
    zh: "只依赖 protobuf 的 C++ 接收库，实时控制程序可直接链接，收到的消息与 Python 版完全相同。",
    en: "A C++ receiver library that only depends on protobuf, for real-time control programs; it gets the same messages as the Python package.",
  },
  "protocol": {
    zh: "iMuninn 协议规范：控制通道 WebSocket、视频和深度走 TCP、位姿和 IMU 走 UDP，以及握手、版本与时间同步规则。",
    en: "The iMuninn protocol specification: WebSocket control channel, TCP for video and depth, UDP for pose and IMU, handshake, versioning and time sync.",
  },
  "protocol/messages": {
    zh: "Protocol message reference generated from imuninn.proto: every Protobuf message, field and enum.",
    en: "Protocol message reference generated from imuninn.proto: every Protobuf message, field and enum with its comments.",
  },
  "protocol/proto": {
    zh: "iMuninn 协议的 Protobuf 定义文件 imuninn.proto 全文。",
    en: "The full imuninn.proto Protobuf definition of the iMuninn protocol.",
  },
  "phone/ios-app": {
    zh: "iMuninn iOS App 使用说明：服务状态、预览、采集控制、网络地址和全部参数配置，以及前台运行等限制。",
    en: "Using the iMuninn iOS app: server status, preview, capture controls, network addresses and the full configuration, plus limits such as staying in the foreground.",
  },
  "phone/android": {
    zh: "iMuninn Android 版：ARCore 位姿和深度、Camera2 相机控制、H.264 视频和 IMU，与 iOS 版使用相同的协议；APK 在 GitHub Releases 下载。",
    en: "iMuninn for Android: ARCore pose and depth, Camera2 camera controls, H.264 video and IMU on the same protocol as the iOS app; APK on GitHub Releases.",
  },
  "phone/privacy": {
    zh: "iMuninn App 隐私政策：不收集任何个人数据，没有账号和服务器，数据只通过局域网发送到你自己的电脑。",
    en: "Privacy policy of the iMuninn app: no personal data is collected, there are no accounts or servers, and data only goes over the local network to your own computer.",
  },
  "agents/mcp": {
    zh: "imuninn-mcp：让 Claude Code 等 AI agent 通过 MCP 工具连接 iPhone、修改参数、截图和录制数据。",
    en: "imuninn-mcp lets AI agents such as Claude Code connect to an iPhone, change parameters, grab frames and record data through MCP tools.",
  },
};
