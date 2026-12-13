# Android

Android 版与 iOS 版功能相同，协议完全一样，`imuninn list` 一样能发现（NsdManager 注册同一个服务）。还没有上架 Google Play：从 [GitHub Releases](https://github.com/Bardreamaster/imuninn/releases) 下载 `imuninn-android-<版本>.apk` 安装（手机上打开文件并允许“安装未知应用”，或在电脑上 `adb install -r`），也可以从源码构建（`npx expo run:android`，见 [开发者文档：Android](../dev/05-android.md)）。需要 Android 7 以上的 arm64 手机。

与 iOS 的差别：

- **AR 模式**用 ARCore，需要手机支持 ARCore 并装有 Google Play Services for AR；不支持的手机只有相机模式。追踪受限时（刚启动还没定位、镜头被遮住、对着没有纹理的表面）ARCore 没有位姿，App 不发 `ar_pose`，`imuninn status`（`SessionState.tracking`）和手机上的“追踪”一栏都显示 `limited`；追踪恢复后位姿继续。
- **深度**来自 ARCore Depth API（多数机型由运动估计，没有 LiDAR）：打开后要移动手机一两秒才出第一帧，量程和精度低于 LiDAR。`depth.smoothed` 默认开（补全并滤波过的深度图，没有置信度）；关掉得到稀疏的原始深度加置信度。对着没有纹理的表面（比如纯白的墙）时没有深度帧；分辨率由 ARCore 决定（Pixel 10a 上是 160x90）。相机模式下没有深度：iPhone 的前置 TrueDepth 深度在 Android 上没有对应的传感器。
- **IMU 速率**的上限取自手机的加速度计和陀螺仪，各机型不同（Pixel 10a 为 400 Hz，iPhone 为 100 Hz）；`imu.rate_hz` 设多少就按多少输出，400 Hz 时相邻样本间隔 2.48 ms。速率越高 CPU 占用和发热越大，按需要设置。
- **GPS 与气压计**（v9）两边都有。Android 的海拔要 Android 14 以上才有（更老的系统只给椭球高）；气压计频率可调（`baro.rate_hz`），相对高度由气压换算。见 [GPS 与气压计](../python/12-gps-barometer.md)。
- **镜头**：相机模式下有 `wide`、`front`，手机有的话还有 `ultra_wide` / `telephoto`（包括 Pixel 那样藏在主摄逻辑相机后面的镜头）。AR 模式固定用主摄。
- **AR 模式下的相机控制**只有对焦（自动 / 固定）和手电，其余由 ARCore 管；相机模式下全部可调。
- **相机参数**映射到 Camera2：手动曝光 / 白平衡 / 对焦分别需要设备支持 `MANUAL_SENSOR`、`MANUAL_POST_PROCESSING`、可变焦镜头，缺失时自动退化为锁定 / 预设 / 自动。
- **相机模式下进出全屏预览或关闭预览**，视频会短暂中断一下（Camera2 要重建采集会话），IMU 和音频不受影响。
