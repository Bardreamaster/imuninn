# Phone teleoperation: ARKit 6-DoF pose as a robot controller

ARKit and ARCore track a phone's position and orientation in the room using only the phone's own camera and IMU. That makes a phone a cheap 6-DoF input device: hold it, move it, and a robot arm's end effector or a simulated camera follows. iMuninn streams that pose to Python at 60 Hz, along with the video the phone sees, so the same device can drive the robot and record the demonstration.

## Get the pose

```python
import imuninn

with imuninn.connect() as dev:
    dev.start()
    for pose in dev.iter("ar_pose"):
        print(pose.world_pos_device, pose.world_quat_device)   # metres, quaternion (x, y, z, w)
```

`world` is z up with its origin where the AR session started; `pose.world_tf_device` is the same pose as a 4×4 matrix. MuJoCo and Isaac expect `wxyz` quaternions: use `imuninn.frames.xyzw_to_wxyz()`. See [Coordinate frames](../python/11-frames.md).

## Relative motion with a clutch

Teleoperation usually sends motion relative to a reference pose, re-anchored whenever the operator lets go, so the arm never jumps:

```python
import imuninn
from imuninn.frames import inv_tf

TRACKING_NORMAL = 3

with imuninn.connect() as dev:
    dev.start()
    ref = None
    for pose in dev.iter("ar_pose"):
        if pose.tracking != TRACKING_NORMAL or not clutch_pressed():
            ref = None                       # released, or tracking is unreliable: stop following
            continue
        if ref is None:
            ref = pose.world_tf_device       # anchor on the first frame after pressing
        delta = inv_tf(ref) @ pose.world_tf_device   # 4×4 motion since the anchor, in the anchor frame
        send_target(delta)                   # your robot: add to the end-effector pose, solve IK
```

`clutch_pressed()` and `send_target()` are yours to write: use a key, a foot pedal or a gripper trigger on the PC side as the clutch. Always stop on `tracking != 3`: ARKit reports limited tracking when the camera is covered or the scene has too little texture.

## Latency and rate

| | Value |
| --- | --- |
| Pose rate | 60 Hz |
| One-way latency, USB (iPhone 17 Pro) | about 39 ms |
| Control round trip, Wi‑Fi | about 8 ms |

For smoother control at higher rates, interpolate between poses or blend in the IMU stream (100 Hz on iPhone, 400 Hz on a Pixel 10a).

## Record demonstrations

Run `imuninn record -o demo.mcap` next to your control loop to keep video, pose and IMU of every demonstration with timestamps, or attach a second phone as a wrist camera: several receivers can connect to one phone, and one program can connect to several phones. See [Record a dataset](04-dataset-mcap.md).

## Connect it to your robot

iMuninn gives you the pose, the video and the clock; feed the pose into your own inverse kinematics or robot driver. Other phone teleoperation tools, including complete pipelines for specific arms, are listed in [Similar tools](../start/03-alternatives.md).
