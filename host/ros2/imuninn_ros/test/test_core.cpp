// The C++ conversions against values computed by the Python package (test/reference.txt,
// written by test/gen_reference.py): frames, AR pose, IMU sign and the Apple LZ4 framing.
#include <algorithm>
#include <fstream>
#include <iterator>
#include <sstream>
#include <string>
#include <vector>

#include <gtest/gtest.h>

#include "imuninn_ros/codecs.hpp"
#include "imuninn_ros/frames.hpp"

using imuninn_ros::FrameConverter;
namespace ipb = imuninn_ros::pb;   // not "pb": newer protobuf headers declare a global namespace pb

namespace {

std::string unhex(const std::string& h) {
  std::string out;
  for (size_t i = 0; i + 1 < h.size(); i += 2) out += char(std::stoi(h.substr(i, 2), nullptr, 16));
  return out;
}

void expect_tf(const tf2::Transform& t, const std::vector<double>& e, const std::string& what) {
  tf2::Quaternion q = t.getRotation();
  if (q.w() < 0) q = tf2::Quaternion(-q.x(), -q.y(), -q.z(), -q.w());
  const double got[7] = {t.getOrigin().x(), t.getOrigin().y(), t.getOrigin().z(), q.x(), q.y(), q.z(), q.w()};
  // w = 0 rotations have two equivalent signs
  double sign = 1.0;
  if (std::abs(e[6]) < 1e-9 && got[3] * e[3] + got[4] * e[4] + got[5] * e[5] < 0) sign = -1.0;
  for (int i = 0; i < 7; ++i) EXPECT_NEAR(i < 3 ? got[i] : sign * got[i], e[i], 1e-9) << what << " [" << i << "]";
}

}  // namespace

TEST(Core, MatchesPythonReference) {
  std::ifstream in(REFERENCE_FILE);
  ASSERT_TRUE(in.good()) << REFERENCE_FILE;
  FrameConverter conv;
  std::string line;
  int models = 0, frames = 0, poses = 0, imus = 0, blobs = 0;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream ss(line);
    std::string kind;
    ss >> kind;
    if (kind == "model") {
      int platform;
      std::string cap, model;
      ss >> platform >> cap;
      std::getline(ss >> std::ws, model);
      conv = FrameConverter(model, ipb::Platform(platform), cap == "-" ? "" : cap);
      ++models;
    } else if (kind == "frame") {
      std::string name;
      ss >> name;
      std::vector<double> e(7);
      for (double& v : e) ss >> v;
      bool found = false;
      for (const auto& f : conv.frames())
        if (f.name == name) {
          expect_tf(f.device_tf, e, name);
          found = true;
        }
      EXPECT_TRUE(found) << name;
      ++frames;
    } else if (kind == "pose") {
      std::vector<double> v(14);
      for (double& x : v) ss >> x;
      ipb::PoseSample s;
      s.mutable_position()->set_x(v[0]);
      s.mutable_position()->set_y(v[1]);
      s.mutable_position()->set_z(v[2]);
      s.mutable_orientation()->set_x(v[3]);
      s.mutable_orientation()->set_y(v[4]);
      s.mutable_orientation()->set_z(v[5]);
      s.mutable_orientation()->set_w(v[6]);
      expect_tf(conv.world_tf_device(s), std::vector<double>(v.begin() + 7, v.end()), "pose");
      ++poses;
    } else if (kind == "imu") {
      std::vector<double> v(12);
      for (double& x : v) ss >> x;
      ipb::ImuSample s;
      s.mutable_accel()->set_x(v[0]);
      s.mutable_accel()->set_y(v[1]);
      s.mutable_accel()->set_z(v[2]);
      s.mutable_gyro()->set_x(v[3]);
      s.mutable_gyro()->set_y(v[4]);
      s.mutable_gyro()->set_z(v[5]);
      double a[3], g[3];
      conv.imu(s, a, g);
      for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(a[i], v[6 + i], 1e-12);
        EXPECT_NEAR(g[i], v[9 + i], 1e-12);
      }
      ++imus;
    } else if (kind == "lz4") {
      std::string comp, raw;
      ss >> comp >> raw;
      raw = unhex(raw);
      std::vector<uint8_t> out = imuninn_ros::apple_lz4_decode(unhex(comp), raw.size());
      EXPECT_EQ(std::string(out.begin(), out.end()), raw);
      EXPECT_THROW(imuninn_ros::apple_lz4_decode(unhex(comp), raw.size() + 1), std::runtime_error);
      ++blobs;
    } else if (kind == "lz4gen") {
      std::string comp;
      size_t n;
      ss >> comp >> n;
      std::vector<uint8_t> raw(n);
      for (size_t i = 0; i < n; ++i) raw[i] = uint8_t((i * 31 + (i >> 8) * 17 + (i >> 13)) % 251);
      EXPECT_EQ(imuninn_ros::apple_lz4_decode(unhex(comp), n), raw);
      ++blobs;
    }
  }
  EXPECT_EQ(models, 3);
  EXPECT_GT(frames, 6);
  EXPECT_GT(poses, 10);
  EXPECT_GT(imus, 6);
  EXPECT_EQ(blobs, 4);
}

TEST(Core, UnknownModelHasOnlyImuFrame) {
  FrameConverter conv("not-a-phone", ipb::PLATFORM_IOS, "");
  EXPECT_FALSE(conv.known());
  ASSERT_EQ(conv.frames().size(), 1u);
  EXPECT_EQ(conv.frames()[0].name, "imu");
  EXPECT_TRUE(FrameConverter("iphone-17-pro", ipb::PLATFORM_IOS, "").known());
  EXPECT_EQ(imuninn_ros::camera_name("back_ultra_wide"), "ultra_wide");
  EXPECT_EQ(imuninn_ros::camera_name("", "telephoto"), "telephoto");
}

// The fixture is 12 frames of ffmpeg's test pattern, 64x48, an IDR every 6 frames, one access
// unit delimiter per frame (the fake phone in the end-to-end test sends the same file).
TEST(Core, DecodesH264FromAKeyframeOn) {
  std::ifstream in(H264_FILE, std::ios::binary);
  ASSERT_TRUE(in.good()) << H264_FILE;
  const std::string raw((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
  const std::string aud("\x00\x00\x00\x01\x09", 5);
  std::vector<std::string> units;
  for (size_t a = raw.find(aud); a != std::string::npos;) {
    const size_t b = raw.find(aud, a + 1);
    units.push_back(raw.substr(a, b == std::string::npos ? b : b - a));
    a = b;
  }
  ASSERT_EQ(units.size(), 12u);

  imuninn_ros::VideoDecoder decoder;
  imuninn_ros::RgbImage img;
  ipb::VideoFrame frame;
  frame.set_format(ipb::PIXEL_FORMAT_H264_NAL);
  int decoded = 0;
  for (size_t i = 3; i < units.size(); ++i) {   // start in the middle of a group of pictures
    frame.set_data(units[i]);
    frame.set_keyframe(i % 6 == 0);
    const bool got = decoder.decode(frame, img);
    EXPECT_EQ(got, i >= 6) << "frame " << i;   // nothing until the keyframe at 6, then one picture per frame
    if (!got) continue;
    ++decoded;
    EXPECT_EQ(img.width, 64u);
    EXPECT_EQ(img.height, 48u);
    ASSERT_EQ(img.data.size(), 64u * 48u * 3u);
    int lo = 255, hi = 0;
    for (uint8_t v : img.data) {
      lo = std::min<int>(lo, v);
      hi = std::max<int>(hi, v);
    }
    EXPECT_GT(hi - lo, 100);   // a picture, not a flat frame
  }
  EXPECT_EQ(decoded, 6);

  decoder.reset();              // after a reset it waits for a keyframe again
  frame.set_data(units[7]);
  frame.set_keyframe(false);
  EXPECT_FALSE(decoder.decode(frame, img));
  frame.set_format(ipb::PIXEL_FORMAT_NV12);
  EXPECT_FALSE(decoder.decode(frame, img));   // not an encoded format
}
