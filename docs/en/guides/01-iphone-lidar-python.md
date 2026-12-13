# Stream iPhone LiDAR depth to Python

An iPhone Pro (12 Pro or later) has a LiDAR scanner that gives a metric depth map up to 60 times a second. With iMuninn you read it live in Python as a NumPy array, together with the colour video, the camera intrinsics and the phone's 6-DoF pose. It works over Wi‑Fi or a USB cable and needs nothing but `pip` on the PC.

## What you need

- An iPhone with LiDAR and the free [iMuninn app](https://apps.apple.com/app/id6832343388)
- A computer on the same network, or connected with the USB cable
- Python 3.10 or later

```bash
pip install "imuninn[all]"
imuninn list                    # the phone should show up
```

## Read depth frames

```python
import imuninn

with imuninn.connect() as dev:                 # first phone found
    dev.set("depth.enabled", True)
    dev.start()
    for frame in dev.iter("depth"):
        depth_mm, conf = imuninn.depth.decode(frame)   # uint16 (H, W) millimetres, 0 = invalid
        metres = imuninn.depth.to_metres(depth_mm)     # float32, NaN where invalid
        print(metres.shape, frame.intrinsics.fx)
```

Each frame is 256×192 in sensor orientation (the size ARKit provides; `decode` turns it upright by default), in millimetres along the optical axis, with a per-pixel confidence of 0, 1 or 2. Frames are compressed losslessly with LZ4 and decoded for you.

## Make a point cloud

Depth is registered to the main camera and every frame carries its own intrinsics. The intrinsics describe the image as the sensor sends it, so decode without the upright rotation before back-projecting:

```python
import numpy as np

depth_mm, _ = imuninn.depth.decode(frame, upright=False)   # sensor orientation, matches the intrinsics
z = imuninn.depth.to_metres(depth_mm)
k = frame.intrinsics
v, u = np.indices(z.shape)
pts_cam = np.stack([(u - k.cx) * z / k.fx, (v - k.cy) * z / k.fy, z], axis=-1).reshape(-1, 3)
pts_cam = pts_cam[np.isfinite(pts_cam[:, 2])]
```

To see the coloured cloud moving with the phone's pose, no code is needed:

```bash
imuninn rerun --start --depth --points
```

To put points in a fixed world frame yourself, combine them with the pose stream as shown in [Coordinate frames](../python/11-frames.md).

## Front TrueDepth depth

iPhones with Face ID also have a TrueDepth camera on the front. In camera mode, pick the front lens and the same `depth` stream comes from it, up to 640×480 at 30 Hz:

```python
dev.set("session.mode", "camera")
dev.set("rgb.lens", "front")
dev.set("depth.enabled", True)
for frame in dev.iter("depth"):
    depth_mm, _ = imuninn.depth.decode(frame)      # frame.camera == "front"
```

Sizes, rates and bandwidth are in [Depth and MCAP](../python/05-depth-mcap.md).

## Record RGB‑D to a file

```bash
imuninn record --start --depth -o scan.mcap     # Ctrl-C to stop
imuninn rerun --mcap scan.mcap                  # replay
```

The MCAP file holds video, depth, pose and IMU with their timestamps; see [Depth and MCAP](../python/05-depth-mcap.md).

## Good to know

- Depth needs AR mode (the default). Turning it on restarts the capture session, which takes about a second.
- LiDAR range is roughly 5 m indoors; the confidence map tells you which pixels to keep.
- On Android, the same code receives ARCore depth. See [Android](../phone/02-android.md).
- Looking for other ways to do this? See [Similar tools](../start/03-alternatives.md).
