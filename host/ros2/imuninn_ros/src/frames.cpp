#include "imuninn_ros/frames.hpp"

#include <algorithm>
#include <cctype>

#include "frames_data.hpp"

namespace imuninn_ros {

namespace {

tf2::Matrix3x3 mat(const double m[3][3]) {
  return tf2::Matrix3x3(m[0][0], m[0][1], m[0][2], m[1][0], m[1][1], m[1][2], m[2][0], m[2][1], m[2][2]);
}

std::string norm(const std::string& s) {
  std::string out;
  for (unsigned char c : s)
    if (std::isalnum(c)) out += char(std::tolower(c));
  return out;
}

const data::Model* find_model(const std::string& model) {
  if (model.empty()) return nullptr;
  std::string slug = model;
  for (const auto& id : data::kIdentifiers)
    if (model == id.identifier) slug = id.slug;
  const std::string key = norm(slug);
  for (const auto& m : data::kModels)
    if (slug == m.slug || key == norm(m.name) || key == norm(m.slug)) return &m;
  return nullptr;
}

}  // namespace

std::string camera_name(const std::string& wire, const std::string& fallback) {
  if (wire == "back_wide" || wire == "main" || wire == "wide") return "main";
  if (wire == "back_ultra_wide" || wire == "ultra_wide" || wire == "ultraWide") return "ultra_wide";
  if (wire == "back_telephoto" || wire == "telephoto") return "telephoto";
  if (wire == "front") return "front";
  return fallback;
}

FrameConverter::FrameConverter(const std::string& model, pb::Platform platform,
                               const std::string& ar_capture_device_type) {
  const bool android = platform == pb::PLATFORM_ANDROID;
  accel_scale_ = android ? data::kAccelScaleAndroid : data::kAccelScaleIos;
  gyro_scale_ = android ? data::kGyroScaleAndroid : data::kGyroScaleIos;
  ar_camera_ = data::kDefaultArCamera;
  for (const auto& t : data::kCaptureDeviceTypes)
    if (ar_capture_device_type == t.type) ar_camera_ = t.camera;

  tf2::Vector3 ar_cam_pos(0, 0, 0);
  if (const data::Model* m = find_model(model)) {
    known_ = true;
    model_name_ = m->name;
    for (int i = 0; i < m->frame_count; ++i) {
      const data::Frame& f = m->frames[i];
      tf2::Transform t(mat(f.R), tf2::Vector3(f.origin[0], f.origin[1], f.origin[2]));
      frames_.push_back({f.name, t});
      if (f.name == "cam_" + ar_camera_ + "_optical") ar_cam_pos = t.getOrigin();
    }
  }
  frames_.push_back({"imu", tf2::Transform::getIdentity()});

  world_tf_ar_ = tf2::Transform(mat(data::kWorldRotAr), tf2::Vector3(0, 0, 0));
  arcam_tf_device_ = tf2::Transform(mat(data::kDeviceRotArcam), ar_cam_pos).inverse();
}

tf2::Transform FrameConverter::world_tf_device(const pb::PoseSample& s) const {
  tf2::Quaternion q(s.orientation().x(), s.orientation().y(), s.orientation().z(), s.orientation().w());
  if (q.length2() == 0) q = tf2::Quaternion::getIdentity();
  q.normalize();
  tf2::Transform ar_tf_arcam(q, tf2::Vector3(s.position().x(), s.position().y(), s.position().z()));
  return world_tf_ar_ * ar_tf_arcam * arcam_tf_device_;
}

void FrameConverter::imu(const pb::ImuSample& s, double accel[3], double gyro[3]) const {
  accel[0] = s.accel().x() * accel_scale_ + 0.0;
  accel[1] = s.accel().y() * accel_scale_ + 0.0;
  accel[2] = s.accel().z() * accel_scale_ + 0.0;
  gyro[0] = s.gyro().x() * gyro_scale_ + 0.0;
  gyro[1] = s.gyro().y() * gyro_scale_ + 0.0;
  gyro[2] = s.gyro().z() * gyro_scale_ + 0.0;
}

}  // namespace imuninn_ros
