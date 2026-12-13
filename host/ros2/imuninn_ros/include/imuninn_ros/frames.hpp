// Unified coordinate frames for the C++ node (frame_convention 1): the same conversion the
// Python package does in imuninn.frames, with the constants generated at build time from
// protocol/frames/convention.json and iphone-frames.json (frames_data.hpp).
//
//   world            z up, x = camera heading at AR session start, y left (REP 103)
//   device           display centre; x right edge, y top edge, z out of the screen
//   imu              = device; accelerometer as specific force (REP 145)
//   cam_*_optical    OpenCV axes of the native image (x right, y down, z forward)
#pragma once

#include <string>
#include <vector>

#include <tf2/LinearMath/Transform.h>

#include "imuninn.pb.h"

namespace imuninn_ros {

namespace pb = ::imuninn::v1;

struct NamedFrame {
  std::string name;          // e.g. "cam_main_optical"
  tf2::Transform device_tf;  // pose of the frame in `device`
};

// "back_wide" / "back_ultra_wide" / "back_telephoto" / "front" (VideoFrame.camera) ->
// "main" / "ultra_wide" / "telephoto" / "front"; `fallback` when empty or unknown.
std::string camera_name(const std::string& wire, const std::string& fallback = "main");

class FrameConverter {
 public:
  // `model`: hardware identifier ("iPhone18,1"), dataset key ("iphone-17-pro") or name
  // ("iPhone 17 Pro"). Unknown model: camera offsets are zero and known() is false.
  FrameConverter(const std::string& model, pb::Platform platform, const std::string& ar_capture_device_type);
  FrameConverter() : FrameConverter("", pb::PLATFORM_IOS, "") {}

  bool known() const { return known_; }
  const std::string& model_name() const { return model_name_; }
  const std::string& ar_camera() const { return ar_camera_; }
  // Every frame of the model except `device`, plus `imu` (identity).
  const std::vector<NamedFrame>& frames() const { return frames_; }

  // ARKit pose (ARCamera.transform in the y-up AR world) -> world_tf_device.
  tf2::Transform world_tf_device(const pb::PoseSample& sample) const;
  // Accelerometer (m/s^2, REP 145 sign) and gyroscope (rad/s) in the imu frame.
  void imu(const pb::ImuSample& sample, double accel[3], double gyro[3]) const;

 private:
  bool known_ = false;
  std::string model_name_;
  std::string ar_camera_;
  double accel_scale_ = -1.0, gyro_scale_ = 1.0;
  std::vector<NamedFrame> frames_;
  tf2::Transform world_tf_ar_;
  tf2::Transform arcam_tf_device_;
};

}  // namespace imuninn_ros
