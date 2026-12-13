# 用手机做遥操作：把 ARKit 6DoF 位姿当作机器人控制输入

ARKit 和 ARCore 只靠手机自己的相机和 IMU，就能跟踪手机在房间里的位置和朝向。于是手机就成了一个便宜的 6DoF 输入设备：拿着它移动，机械臂末端或仿真里的相机跟着动。iMuninn 以 60 Hz 把这个位姿发到 Python，同时还有手机看到的视频，所以同一台设备既能控制机器人，又能记录示教数据。

## 获取位姿

```python
import imuninn

with imuninn.connect() as dev:
    dev.start()
    for pose in dev.iter("ar_pose"):
        print(pose.world_pos_device, pose.world_quat_device)   # 米，四元数 (x, y, z, w)
```

`world` 坐标系 z 朝上，原点在 AR 会话开始的位置；`pose.world_tf_device` 是同一个位姿的 4×4 矩阵。MuJoCo 和 Isaac 使用 `wxyz` 四元数，用 `imuninn.frames.xyzw_to_wxyz()` 转换。见[坐标系](../python/11-frames.md)。

## 带离合的相对运动

遥操作通常发送相对于参考位姿的运动，操作者松手后重新设定参考，这样机械臂不会跳变：

```python
import imuninn
from imuninn.frames import inv_tf

TRACKING_NORMAL = 3

with imuninn.connect() as dev:
    dev.start()
    ref = None
    for pose in dev.iter("ar_pose"):
        if pose.tracking != TRACKING_NORMAL or not clutch_pressed():
            ref = None                       # 松开了，或者跟踪不可靠：停止跟随
            continue
        if ref is None:
            ref = pose.world_tf_device       # 按下后的第一帧作为参考
        delta = inv_tf(ref) @ pose.world_tf_device   # 相对参考的 4×4 运动，表达在参考坐标系下
        send_target(delta)                   # 你的机器人：叠加到末端位姿上，再解逆运动学
```

`clutch_pressed()` 和 `send_target()` 由你来实现：离合可以用电脑端的按键、脚踏开关或夹爪扳机。`tracking != 3` 时一定要停下：相机被遮挡或场景纹理太少时，ARKit 会报告跟踪受限。

## 延迟和频率

| | 数值 |
| --- | --- |
| 位姿频率 | 60 Hz |
| 单向延迟，USB（iPhone 17 Pro） | 约 39 ms |
| 控制往返延迟，Wi‑Fi | 约 8 ms |

想在更高频率下控制得更平滑，可以在位姿之间插值，或者融合 IMU 数据流（iPhone 100 Hz，Pixel 10a 400 Hz）。

## 记录示教数据

在控制循环旁边运行 `imuninn record -o demo.mcap`，就能保存每次示教带时间戳的视频、位姿和 IMU；也可以再接一台手机当腕部相机：一台手机可以同时被多个接收端连接，一个程序也可以同时连接多台手机。见[采集数据集](04-dataset-mcap.md)。

## 接到你的机器人上

iMuninn 提供位姿、视频和时钟，把位姿接到你自己的逆运动学或机器人驱动上即可。其他手机遥操作工具（包括针对特定机械臂的完整流程）见[同类工具](../start/03-alternatives.md)。
