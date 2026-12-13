# 用手机采集视觉惯性数据集（MCAP）

做 SLAM 和视觉惯性里程计实验、机器人学习的示教数据，或者相机标定，常常需要时间同步的视频、IMU、位姿和深度，并带上内参和时间戳。手机可以全部提供；iMuninn 在你的电脑上把它们录成一个 MCAP 文件，用 Python 直接读回，不需要额外工具。

## 录制

```bash
pip install "imuninn[all]"
imuninn record --start -o run1.mcap              # 手机正在发送的所有数据；Ctrl-C 结束
imuninn record --start --depth -o run2.mcap      # 同时录 LiDAR 深度
imuninn record --start --gps --baro -o run3.mcap # 同时录 GPS 和气压计
imuninn info run1.mcap                           # 每个 topic 的消息数
```

| Topic | 内容 |
| --- | --- |
| `/rgb` | H.264 视频，每帧带内参和旋转角 |
| `/imu` | 加速度计和陀螺仪，iPhone 100 Hz，Pixel 10a 400 Hz |
| `/ar_pose` | ARKit / ARCore 6DoF 位姿和跟踪状态，60 Hz |
| `/depth` | 毫米单位的深度和置信度 |
| `/gps`、`/baro` | 位置（WGS 84）和气压（打开时） |
| `/audio` | 麦克风 PCM（打开时） |
| `/device`、`/capabilities`、`/config` | 手机型号和当时生效的全部设置，包括录制过程中的每次修改 |

消息按手机发出的原样保存，文件里内嵌 Protobuf schema，所以任何支持 Protobuf 的 MCAP 读取工具都能打开。

## 录制前先固定相机

自动曝光、自动白平衡和自动对焦会让画面和内参逐帧变化。做标定和 SLAM 数据集时请锁定它们：

```python
dev.apply_profile("calibration")          # 内置预设
# 或者逐项设置
dev.set("rgb.exposure_mode", "locked")
dev.set("rgb.white_balance_mode", "locked")
dev.set("rgb.focus_mode", "locked")
```

设置可以存成 YAML 预设，以后再次应用，让每次采集使用相同的相机配置，见[核心概念](../python/03-concepts.md)。

## 读回数据

```python
from imuninn.mcap_io import replay

for stream, sample in replay("run1.mcap"):
    if stream == "imu":
        print(sample.header.device_time_ns, sample.accel, sample.gyro)
```

```bash
imuninn rerun --mcap run1.mcap            # 在 Rerun 里查看
imuninn to-rrd run1.mcap                  # 转成 Rerun 的 .rrd 文件
imuninn export-audio run1.mcap            # 把麦克风音轨导出为 WAV
```

## 改为录在手机上

采集时身边没有电脑的话，可以用脚本让手机自己录（`dev.start_recording()` / `dev.stop_recording()`），之后把 `.imuninn` 文件拷出来，运行 `imuninn convert` 得到同样的 MCAP。

## 提示

- 使用基于特征点的方法时，调高 `rgb.bitrate_kbps` 可以保留更多图像细节。
- 要转成 EuRoC / TUM 目录格式，遍历 `replay()` 即可。要得到 ROS 2 bag，运行 `imuninn_ros` 节点并用 `ros2 bag record` 录制，见[在 ROS 2 里使用 iPhone 传感器](05-ros2.md)。
- 离线扫描类 App 和其他录制工具，见[同类工具](../start/03-alternatives.md)。
