# GPS 与气压计

协议 v9 起，手机可以把定位和气压计作为两条流发出来：`gps`（`LocationSample`）和 `baro`（`BarometerSample`）。iOS 和 Android 都支持。两条流默认关闭，各自独立，开关它们不会打断相机。

```python
import imuninn

with imuninn.connect("10.0.0.5") as dev:
    dev.set("gps.enabled", True)       # 第一次打开时手机会弹出定位权限请求
    dev.set("baro.enabled", True)      # iOS 第一次打开时弹出「运动与健身」权限
    dev.start()
    for stream, s in dev.iter():
        if stream == "gps":
            alt = f"{s.altitude_m:.1f} m" if s.HasField("altitude_m") else "未知"
            print(f"{s.latitude_deg:.7f}, {s.longitude_deg:.7f} ±{s.horizontal_accuracy_m:.1f} m 海拔 {alt}")
        elif stream == "baro":
            print(f"{s.pressure_pa / 100:.2f} hPa，相对高度 {s.relative_altitude_m:+.2f} m")
```

## GPS（流 `gps`）

数据来自系统的定位服务：iOS 是 Core Location（卫星定位与 Wi-Fi、基站融合），Android 是系统的 fused provider（Android 12 以上）或 GPS provider。App 请求每秒一次，实际多久来一次取决于信号：室内实测 iPhone 17 Pro 约 5–6 秒一次（最长 12 秒，精度 7–11 m，垂直误差 30 m），Pixel 10a 约 7 秒一次。坐标系是 WGS 84。

| 字段 | 单位 | 说明 |
| --- | --- | --- |
| `latitude_deg` / `longitude_deg` | 度 | 北纬、东经为正 |
| `horizontal_accuracy_m` | 米 | 水平误差半径（约 68%）；室内可能只有 Wi-Fi 定位，数值会到几十米 |
| `altitude_m` | 米 | 海拔（平均海平面以上）。可选 |
| `ellipsoidal_altitude_m` | 米 | WGS 84 椭球高。可选 |
| `vertical_accuracy_m` | 米 | 高度误差。可选 |
| `speed_mps` / `speed_accuracy_mps` | m/s | 地面速度及其误差。可选 |
| `course_deg` / `course_accuracy_deg` | 度 | 运动方向，从正北顺时针。可选；静止时通常没有 |
| `utc_time_ns` | 纳秒 | 这次定位的 UTC 时间（Unix 纪元） |

标了「可选」的字段在手机不知道时不会出现，用 `s.HasField("speed_mps")` 判断，不要把 0 当成「没有」。

| 参数 | 取值 | 默认 | 说明 |
| --- | --- | --- | --- |
| `gps.enabled` | bool | `false` | 开关 |
| `gps.accuracy` | iOS：`best` / `navigation` / `10m` / `100m`；Android：`best` / `100m` | `best` | 期望精度。`navigation` 最准也最耗电；`100m` 省电 |

两个平台的差别：

- **海拔**：iOS 两种高度都给。Android 的定位原本只有椭球高，Android 14 以上再由系统的大地水准面模型换算出海拔；更老的系统只有 `ellipsoidal_altitude_m`。
- **权限**：iOS 是「使用 App 期间」；Android 会同时请求精确和大致位置，只给大致位置也能用，但精度是公里级。
- App 只在前台采集，退到后台就停，定位也一样。

## 气压计（流 `baro`）

| 字段 | 单位 | 说明 |
| --- | --- | --- |
| `pressure_pa` | 帕 | 绝对气压（1 hPa = 100 Pa） |
| `relative_altitude_m` | 米 | 自这条流启动以来的高度变化，向上为正 |

| 参数 | 取值 | 默认 | 说明 |
| --- | --- | --- | --- |
| `baro.enabled` | bool | `false` | 开关 |
| `baro.rate_hz` | 1–25（仅 Android） | 1 | iOS 固定约 1 Hz，没有这个参数 |

iOS 的相对高度由系统给出（`CMAltimeter`）。实测 iPhone 17 Pro 约 0.95 Hz；把手机举起 / 放下约 0.9 m，相对高度要 4–5 秒才走完这一步（系统做了平滑），而且每条读数送到时已经比它的时间戳晚 1.6–2.7 秒，按 `device_time_ns` 对齐即可，不要按到达时间。Android 没有对应接口，由气压按标准大气换算，所以天气变化会让它慢慢漂移；Pixel 10a 静止时相对高度在 ±0.15 m 内抖动。没有气压计的手机不会列出这条流。

## 时间与同步

两条流的 `header.device_time_ns` 和视频、IMU、位姿是同一个设备时钟，可以直接按时间戳对齐。iOS 的定位时间原本是墙钟，App 按这次定位的「年龄」换算到设备时钟；`utc_time_ns` 保留系统给的 UTC 时间，它跟着手机自己的时钟走：一台系统时间快 1.2 秒的 Pixel 10a，`utc_time_ns` 就比校准过的 PC 快 1.2 秒，而 `device_time_ns` 和 IMU 一致（定位送到时比它的时间戳晚 40–150 ms）。和其他流对齐请用 `device_time_ns`。

## 传输、录制与查看

- 和 IMU 一样走 UDP（浏览器走 WebSocket），允许丢包。
- 手机本机录制、`imuninn record`、浏览器录制都会包含它们：MCAP topic `/gps`（`LocationSample`）和 `/baro`（`BarometerSample`）。

```bash
imuninn record --start --gps --baro -o run1.mcap
imuninn watch --start --stream gps --every 1
```

- `imuninn rerun` 把海拔、速度、精度、气压、相对高度画成曲线，并把每次定位画在地图视图上（地图瓦片需要联网）。
- 浏览器查看器的「GPS 与气压计」卡片显示最新读数，不加载地图。
- C++：`client.on_location(...)`、`client.on_barometer(...)`。
