// imuninn_node (C++): bridges one iMuninn phone to ROS 2 topics, TF, services and parameters.
// It wraps the C++ client in host/cpp; the Python node (imuninn_ros/node.py) wraps the Python
// client and publishes the same interface. See the package README for the full list.
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <string>
#include <vector>

#include <diagnostic_msgs/msg/diagnostic_array.hpp>
#include <geometry_msgs/msg/pose_stamped.hpp>
#include <geometry_msgs/msg/transform_stamped.hpp>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/battery_state.hpp>
#include <sensor_msgs/msg/camera_info.hpp>
#include <sensor_msgs/msg/compressed_image.hpp>
#include <sensor_msgs/msg/image.hpp>
#include <sensor_msgs/msg/imu.hpp>
#include <sensor_msgs/msg/magnetic_field.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <tf2_ros/static_transform_broadcaster.h>
#include <tf2_ros/transform_broadcaster.h>

#include "imuninn/client.hpp"
#include "imuninn_ros/codecs.hpp"
#include "imuninn_ros/frames.hpp"

namespace imuninn_ros {

using namespace std::chrono_literals;
using Trigger = std_srvs::srv::Trigger;

namespace {

const char* thermal_name(pb::DeviceHealth::Thermal t) {
  switch (t) {
    case pb::DeviceHealth::THERMAL_NOMINAL: return "nominal";
    case pb::DeviceHealth::THERMAL_FAIR: return "fair";
    case pb::DeviceHealth::THERMAL_SERIOUS: return "serious";
    case pb::DeviceHealth::THERMAL_CRITICAL: return "critical";
    default: return "unknown";
  }
}

const char* tracking_name(int t) {
  switch (t) {
    case pb::TRACKING_STATE_NOT_AVAILABLE: return "not_available";
    case pb::TRACKING_STATE_LIMITED: return "limited";
    case pb::TRACKING_STATE_NORMAL: return "normal";
    default: return "unknown";
  }
}

geometry_msgs::msg::Transform to_msg(const tf2::Transform& t) {
  geometry_msgs::msg::Transform m;
  m.translation.x = t.getOrigin().x();
  m.translation.y = t.getOrigin().y();
  m.translation.z = t.getOrigin().z();
  tf2::Quaternion q = t.getRotation();
  if (q.w() < 0) q = tf2::Quaternion(-q.x(), -q.y(), -q.z(), -q.w());
  m.rotation.x = q.x();
  m.rotation.y = q.y();
  m.rotation.z = q.z();
  m.rotation.w = q.w();
  return m;
}

// ROS parameter name for a phone parameter: "phone.<stream>.<key>" / "phone.session.<key>".
std::string ros_name(const std::string& phone_key) { return "phone." + phone_key; }

}  // namespace

class ImuninnNode : public rclcpp::Node {
 public:
  ImuninnNode() : Node("imuninn") {
    host_ = declare_parameter<std::string>("host", "");
    port_ = int(declare_parameter<int>("port", 7420));
    client_name_ = declare_parameter<std::string>("client_name", "imuninn_ros");
    model_override_ = declare_parameter<std::string>("model", "");
    frame_prefix_ = declare_parameter<std::string>("frame_prefix", "");
    publish_tf_ = declare_parameter<bool>("publish_tf", true);
    publish_static_tf_ = declare_parameter<bool>("publish_static_tf", true);
    auto_start_ = declare_parameter<bool>("auto_start", true);
    stop_on_shutdown_ = declare_parameter<bool>("stop_on_shutdown", false);
    stamp_source_ = declare_parameter<std::string>("stamp_source", "device");
    video_passthrough_ = declare_parameter<bool>("video.passthrough", true);
    video_decode_ = declare_parameter<bool>("video.decode", true);
    reconnect_period_ = declare_parameter<double>("reconnect_period", 2.0);
    time_sync_period_ = declare_parameter<double>("time_sync_period", 60.0);
    watchdog_timeout_ = declare_parameter<double>("watchdog_timeout", 15.0);
    if (stamp_source_ != "device" && stamp_source_ != "receive") {
      RCLCPP_WARN(get_logger(), "stamp_source must be 'device' or 'receive', got '%s': using 'device'",
                  stamp_source_.c_str());
      stamp_source_ = "device";
    }

    imu_pub_ = create_publisher<sensor_msgs::msg::Imu>("imu", 50);
    mag_pub_ = create_publisher<sensor_msgs::msg::MagneticField>("mag", 50);
    pose_pub_ = create_publisher<geometry_msgs::msg::PoseStamped>("pose", 50);
    battery_pub_ = create_publisher<sensor_msgs::msg::BatteryState>("battery", 5);
    diag_pub_ = create_publisher<diagnostic_msgs::msg::DiagnosticArray>("/diagnostics", 5);
    depth_pub_ = create_publisher<sensor_msgs::msg::Image>("depth/image_raw", 5);
    depth_conf_pub_ = create_publisher<sensor_msgs::msg::Image>("depth/confidence", 5);
    depth_info_pub_ = create_publisher<sensor_msgs::msg::CameraInfo>("depth/camera_info", 5);
    // Reserved for the GPS and barometer streams: "fix" (sensor_msgs/NavSatFix)
    // and "pressure" (sensor_msgs/FluidPressure). Nothing is published until the phone sends them.

    video_stream("rgb");   // the main camera's topics exist before the phone connects

    tf_broadcaster_ = std::make_unique<tf2_ros::TransformBroadcaster>(*this);
    static_tf_broadcaster_ = std::make_unique<tf2_ros::StaticTransformBroadcaster>(*this);

    auto service = [this](const char* name, void (imuninn::Client::*fn)()) {
      return create_service<Trigger>(name, [this, fn](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr res) {
        call_client(*res, [fn](imuninn::Client& c) { (c.*fn)(); });
      });
    };
    services_.push_back(service("start", &imuninn::Client::start));
    services_.push_back(service("stop", &imuninn::Client::stop));
    services_.push_back(service("start_recording", &imuninn::Client::start_recording));
    services_.push_back(service("stop_recording", &imuninn::Client::stop_recording));
    services_.push_back(create_service<Trigger>("time_sync", [this](const Trigger::Request::SharedPtr, Trigger::Response::SharedPtr res) {
      call_client(*res, [res](imuninn::Client& c) {
        res->message = "clock offset " + std::to_string(c.time_sync() / 1e6) + " ms";
      });
    }));

    param_callback_ = add_on_set_parameters_callback(
        [this](const std::vector<rclcpp::Parameter>& params) { return on_set_parameters(params); });

    last_time_sync_ = std::chrono::steady_clock::now();
    timer_ = create_wall_timer(200ms, [this] { tick(); });
    diag_timer_ = create_wall_timer(1s, [this] { publish_diagnostics(); });
  }

  ~ImuninnNode() override {
    timer_.reset();
    diag_timer_.reset();
    if (stop_on_shutdown_ && client_ && client_->connected()) {
      try {
        client_->stop();
      } catch (const std::exception&) {
      }
    }
    disconnect();   // joins the receive threads before the publishers go away
  }

 private:
  // -- connection ------------------------------------------------------------------

  void tick() {
    const auto now = std::chrono::steady_clock::now();
    if (client_ && !lost_ && watchdog_timeout_ > 0 &&
        std::chrono::duration<double>(now.time_since_epoch()).count() - last_rx_.load() > watchdog_timeout_) {
      // Quiet for a while (a stopped session sends little): ask the phone something. No answer
      // means the link is dead even though the sockets have not noticed yet.
      try {
        client_->fetch_config();
        touch();
        flowing_ = false;   // the phone is there and has nothing to send
      } catch (const std::exception& e) {
        RCLCPP_WARN(get_logger(), "no answer from the phone after %.0f s of silence: %s", watchdog_timeout_, e.what());
        lost_ = true;
      }
    }
    if (client_ && lost_.exchange(false)) {
      RCLCPP_WARN(get_logger(), "connection to %s lost, reconnecting", host_.c_str());
      disconnect();
      next_connect_ = now + std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                                std::chrono::duration<double>(reconnect_period_));
    }
    if (!client_) {
      if (now >= next_connect_) {
        connect();
        next_connect_ = std::chrono::steady_clock::now() +
                        std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                            std::chrono::duration<double>(reconnect_period_));
      }
      return;
    }
    if (config_dirty_.exchange(false)) sync_parameters_from_phone();
    check_udp();
    check_pose();
    // The two clocks drift apart by a millisecond or two a minute. (Not while a change is being
    // applied: the phone may not answer then.)
    const bool applying = !pending_.empty() && now < applying_until_;
    if (time_sync_period_ > 0 && !applying &&
        std::chrono::duration<double>(now - last_time_sync_).count() >= time_sync_period_) {
      last_time_sync_ = now;
      try {
        client_->time_sync();
      } catch (const std::exception& e) {
        RCLCPP_WARN(get_logger(), "time sync failed: %s", e.what());
      }
    }
  }

  void disconnect() {
    ready_ = false;
    // close() returns once the receive threads have ended, so no callback is still using
    // client_ when it is released.
    if (client_) client_->close();
    client_.reset();
  }

  // "host", "host:port" or "[ipv6]:port" -> host and port (the `port` parameter when none is given).
  void split_host(std::string& host, int& port) const {
    host = host_;
    port = port_;
    std::string digits;
    if (!host.empty() && host.front() == '[') {
      const auto end = host.find(']');
      if (end == std::string::npos) return;
      if (end + 1 < host.size() && host[end + 1] == ':') digits = host.substr(end + 2);
      host = host.substr(1, end - 1);
    } else if (std::count(host.begin(), host.end(), ':') == 1) {
      digits = host.substr(host.find(':') + 1);
      host = host.substr(0, host.find(':'));
    }
    if (!digits.empty() && digits.find_first_not_of("0123456789") == std::string::npos) port = std::stoi(digits);
  }

  void connect() {
    if (host_.empty()) {
      RCLCPP_ERROR_THROTTLE(get_logger(), *get_clock(), 10000,
                            "parameter 'host' is empty: the C++ node has no Bonjour discovery, set host to the "
                            "phone's address (shown in the app, or `imuninn list`)");
      return;
    }
    std::string host;
    int port;
    split_host(host, port);
    auto client = std::make_unique<imuninn::Client>(host, port, client_name_);
    // These run on the client's receive threads: an exception must not escape into them.
    client->on_imu([this](const pb::ImuSample& s) { guarded("imu", [&] { on_imu(s); }); });
    client->on_pose([this](const pb::PoseSample& s) { guarded("pose", [&] { on_pose(s); }); });
    client->on_video([this](const pb::VideoFrame& f) { guarded("video", [&] { on_video(f); }); });
    client->on_depth([this](const pb::DepthFrame& f) { guarded("depth", [&] { on_depth(f); }); });
    client->on_health([this](const pb::DeviceHealth& h) { guarded("health", [&] { on_health(h); }); });
    client->on_gap([this](const pb::Gap& g) { guarded("gap", [&] { on_gap(g); }); });
    client->on_config([this](const pb::DeviceConfig& c) {
      heard_version_ = c.config_version();
      config_dirty_ = true;
    });
    client->on_disconnect([this] { lost_ = true; });
    try {
      client->connect();
    } catch (const std::exception& e) {
      RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 10000, "cannot connect to %s:%d: %s", host.c_str(), port, e.what());
      return;
    }
    const pb::DeviceInfo& info = client->device();
    {
      std::lock_guard<std::mutex> lk(state_mutex_);
      device_ = info;
      frames_ = FrameConverter(model_override_.empty() ? info.model() : model_override_, info.platform(),
                               info.ar_capture_device_type());
      health_.reset();
      tracking_ = -1;
    }
    pending_.clear();
    heard_version_ = client->config().config_version();
    RCLCPP_INFO(get_logger(), "connected to '%s' (%s, app %s, protocol v%u)", info.device_name().c_str(),
                info.model().c_str(), info.app_version().c_str(), info.protocol_version());
    if (info.protocol_version() != imuninn::kProtocolVersion)
      RCLCPP_WARN(get_logger(), "protocol mismatch: phone v%u, this node v%u", info.protocol_version(), imuninn::kProtocolVersion);
    if (!frames_.known())
      RCLCPP_WARN(get_logger(), "no frame data for model '%s': camera offsets are zero (set the 'model' parameter to override)",
                  info.model().c_str());

    // Audio has no message type in the ROS 2 core packages: do not receive it.
    std::vector<std::string> skip;
    for (const auto& s : client->capabilities().streams())
      if (s.kind() == pb::STREAM_KIND_AUDIO) skip.push_back(s.stream_id());
    if (!skip.empty()) client->subscribe(skip, true);

    {
      std::lock_guard<std::mutex> lk(video_mutex_);
      for (auto& [id, vs] : video_) vs->decoder.reset();
    }
    client_ = std::move(client);
    lost_ = false;
    touch();
    connected_at_ = last_rx_.load();
    last_sample_ = last_udp_ = last_tcp_ = first_tcp_ = last_pose_ = 0.0;
    flowing_ = udp_blocked_ = false;
    pose_wanted_ = pose_missing_ = false;
    ready_ = true;   // data callbacks publish from here on
    last_time_sync_ = std::chrono::steady_clock::now();
    if (publish_static_tf_) publish_static_tf();
    declare_phone_parameters();
    if (auto_start_) {
      try {
        client_->start();
      } catch (const std::exception& e) {
        RCLCPP_WARN(get_logger(), "start failed: %s", e.what());
      }
    }
  }

  template <typename F>
  void guarded(const char* what, F&& fn) noexcept {
    try {
      fn();
    } catch (const std::exception& e) {
      if (rclcpp::ok()) RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 5000, "%s sample dropped: %s", what, e.what());
    } catch (...) {
    }
  }

  template <typename F>
  void call_client(Trigger::Response& res, F&& fn) {
    if (!client_ || !client_->connected()) {
      res.success = false;
      res.message = "not connected to the phone";
      return;
    }
    try {
      fn(*client_);
      res.success = true;
    } catch (const std::exception& e) {
      res.success = false;
      res.message = e.what();
    }
  }

  // -- stamps and frames -------------------------------------------------------------

  // Data callbacks run on the client's threads. They return early until ready_ is set (after
  // client_ and frames_ are in place) and the client joins those threads in its destructor, so
  // client_ and frames_ are stable whenever a callback uses them.
  rclcpp::Time stamp(const pb::Header& h) const {
    if (stamp_source_ == "device")
      return rclcpp::Time(client_->to_pc_time_ns(h.device_time_ns()), RCL_SYSTEM_TIME);
    return rclcpp::Clock(RCL_SYSTEM_TIME).now();
  }

  static double mono() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
  void touch() { last_rx_ = mono(); }
  // IMU, pose and health arrive over UDP, video and depth over TCP.
  enum class Via { Udp, Tcp };
  // A sample of a sensor stream arrived. False until the node is ready to publish.
  bool accept(Via via) {
    if (!ready_) return false;
    const double t = mono();
    last_rx_ = last_sample_ = t;
    flowing_ = true;
    if (via == Via::Udp) {
      last_udp_ = t;
    } else {
      if (first_tcp_ == 0.0) first_tcp_ = t;
      last_tcp_ = t;
    }
    return true;
  }

  // -- link --------------------------------------------------------------------------

  // What the phone's configuration says should arrive: a sensor stream that travels over UDP, the
  // AR pose, and how often the phone reports its health (0: never). Health is sent whether or not
  // a session runs.
  void expected(bool& sensors, bool& pose, double& health_period) const {
    sensors = pose = false;
    health_period = 0.0;
    std::map<std::string, int> kinds;
    for (const auto& s : client_->capabilities().streams()) kinds[s.stream_id()] = s.kind();
    const pb::DeviceConfig config = client_->config();
    for (const auto& s : config.streams()) {
      if (!s.enabled()) continue;
      const int kind = kinds[s.stream_id()];
      if (kind == pb::STREAM_KIND_POSE && config.mode() == pb::SESSION_MODE_AR) sensors = pose = true;
      if (kind == pb::STREAM_KIND_IMU) sensors = true;
      if (kind == pb::STREAM_KIND_HEALTH) {
        const auto it = s.params().find("rate_hz");
        double hz = 0.2;
        if (it != s.params().end()) hz = it->second.v_case() == pb::Value::kI ? double(it->second.i()) : it->second.f();
        health_period = 1.0 / std::max(hz, 0.1);
      }
    }
  }

  // The phone sends IMU, pose and health to a UDP port this node opened. A firewall on this
  // computer, or client isolation on the Wi-Fi, drops them without a trace while video and depth
  // (TCP, connected from here) still arrive.
  void check_udp() {
    if (last_udp_ != 0.0) {
      if (udp_blocked_.exchange(false)) RCLCPP_INFO(get_logger(), "IMU, pose and health data arrive now");
      return;
    }
    if (udp_blocked_) return;
    bool sensors, pose;
    double health_period;
    expected(sensors, pose, health_period);
    const double t = mono(), first_tcp = first_tcp_;
    const bool with_frames = sensors && first_tcp != 0.0 && t - first_tcp > kUdpGrace && t - last_tcp_ < 2.0;
    const bool with_health = health_period > 0 && t - connected_at_ > std::max(2 * kUdpGrace, 2.5 * health_period);
    if (!with_frames && !with_health) return;
    udp_blocked_ = true;
    RCLCPP_WARN(get_logger(),
                "no IMU, pose or health data from %s%s. They come over UDP: allow incoming UDP from the phone in this "
                "computer's firewall, and switch off client isolation on the Wi-Fi",
                host_.c_str(), with_frames ? " while video or depth arrives" : "");
  }

  // In AR mode a pose comes with every camera frame. A phone that has none to give sends none: an
  // Android phone does that while its AR tracking is limited. The other streams go on, and pose
  // and /tf simply stop.
  void check_pose() {
    const double t = mono();
    bool sensors = false, pose = false;
    double health_period;
    const bool arriving = last_udp_ != 0.0 && t - last_sample_ < 1.0;   // other samples are coming in
    if (arriving) expected(sensors, pose, health_period);
    const bool wanted = arriving && pose;
    if (wanted && !pose_wanted_) pose_wait_from_ = t;
    pose_wanted_ = wanted;
    const bool missing = wanted && t - std::max(last_pose_.load(), pose_wait_from_) > kPoseGrace;
    if (missing && !pose_missing_)
      RCLCPP_WARN(get_logger(), "no pose from %s: its AR tracking is limited. pose and /tf pause until the phone tracks again",
                  host_.c_str());
    if (pose_missing_ && wanted && !missing) RCLCPP_INFO(get_logger(), "the pose arrives again");
    pose_missing_ = missing;
  }

  std::string frame(const std::string& name) const { return frame_prefix_ + name; }

  void publish_static_tf() {
    std::vector<geometry_msgs::msg::TransformStamped> tfs;
    for (const NamedFrame& f : frames_.frames()) {
      geometry_msgs::msg::TransformStamped t;
      t.header.stamp = now();
      t.header.frame_id = frame("device");
      t.child_frame_id = frame(f.name);
      t.transform = to_msg(f.device_tf);
      tfs.push_back(t);
    }
    static_tf_broadcaster_->sendTransform(tfs);
  }

  // -- data --------------------------------------------------------------------------

  void on_imu(const pb::ImuSample& s) {
    if (!accept(Via::Udp)) return;
    double a[3], g[3];
    frames_.imu(s, a, g);
    sensor_msgs::msg::Imu m;
    m.header.stamp = stamp(s.header());
    m.header.frame_id = frame("imu");
    m.orientation_covariance[0] = -1.0;   // no orientation estimate in this message (REP 145)
    m.angular_velocity.x = g[0];
    m.angular_velocity.y = g[1];
    m.angular_velocity.z = g[2];
    m.linear_acceleration.x = a[0];
    m.linear_acceleration.y = a[1];
    m.linear_acceleration.z = a[2];
    imu_pub_->publish(m);
    if (s.has_mag() && (s.mag().x() != 0 || s.mag().y() != 0 || s.mag().z() != 0)) {
      sensor_msgs::msg::MagneticField mm;
      mm.header = m.header;
      mm.magnetic_field.x = s.mag().x() * 1e-6;   // uT -> T
      mm.magnetic_field.y = s.mag().y() * 1e-6;
      mm.magnetic_field.z = s.mag().z() * 1e-6;
      mag_pub_->publish(mm);
    }
  }

  void on_pose(const pb::PoseSample& s) {
    if (!accept(Via::Udp)) return;
    last_pose_ = mono();
    tracking_ = int(s.tracking());
    if (s.tracking() == pb::TRACKING_STATE_NOT_AVAILABLE) return;   // no pose to report
    geometry_msgs::msg::TransformStamped t;
    t.header.stamp = stamp(s.header());
    t.header.frame_id = frame("world");
    t.child_frame_id = frame("device");
    t.transform = to_msg(frames_.world_tf_device(s));
    geometry_msgs::msg::PoseStamped p;
    p.header = t.header;
    p.pose.position.x = t.transform.translation.x;
    p.pose.position.y = t.transform.translation.y;
    p.pose.position.z = t.transform.translation.z;
    p.pose.orientation = t.transform.rotation;
    pose_pub_->publish(p);
    if (publish_tf_) tf_broadcaster_->sendTransform(t);
  }

  static sensor_msgs::msg::CameraInfo camera_info(const pb::Intrinsics& k, uint32_t width, uint32_t height,
                                                  const std_msgs::msg::Header& header) {
    sensor_msgs::msg::CameraInfo ci;
    ci.header = header;
    ci.width = k.width() ? k.width() : width;
    ci.height = k.height() ? k.height() : height;
    ci.distortion_model = "plumb_bob";
    ci.d.assign(k.distortion().begin(), k.distortion().end());
    if (ci.d.size() < 5) ci.d.resize(5, 0.0);
    ci.k = {k.fx(), 0, k.cx(), 0, k.fy(), k.cy(), 0, 0, 1};
    ci.r = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    ci.p = {k.fx(), 0, k.cx(), 0, 0, k.fy(), k.cy(), 0, 0, 0, 1, 0};
    return ci;
  }

  struct VideoStream {
    std::string base;   // topic prefix: "" for the main stream
    rclcpp::Publisher<sensor_msgs::msg::CompressedImage>::SharedPtr h264, h265;
    rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr raw;
    rclcpp::Publisher<sensor_msgs::msg::CameraInfo>::SharedPtr info;
    VideoDecoder decoder;
    bool decoding = false;
  };

  VideoStream& video_stream(const std::string& stream_id) {
    auto it = video_.find(stream_id);
    if (it != video_.end()) return *it->second;
    // The main video stream "rgb" publishes at the namespace root; any other video stream
    // under its own stream id.
    const std::string base = stream_id == "rgb" || stream_id.empty() ? "" : stream_id + "/";
    auto vs = std::make_unique<VideoStream>();
    vs->base = base;
    // image/h265 is created when the phone first sends HEVC (it sends H.264 today).
    if (video_passthrough_) vs->h264 = create_publisher<sensor_msgs::msg::CompressedImage>(base + "image/h264", 5);
    if (video_decode_) vs->raw = create_publisher<sensor_msgs::msg::Image>(base + "image_raw", 2);
    vs->info = create_publisher<sensor_msgs::msg::CameraInfo>(base + "camera_info", 5);
    return *(video_[stream_id] = std::move(vs));
  }

  void warn_mirrored(bool mirrored) {
    if (mirrored && !warned_mirrored_.exchange(true))
      RCLCPP_WARN(get_logger(), "the phone sends a mirrored image: camera_info describes the image as sent, "
                                "turn mirroring off on the phone for metric use");
  }

  void on_video(const pb::VideoFrame& f) {
    if (!accept(Via::Tcp)) return;
    std::lock_guard<std::mutex> lk(video_mutex_);
    VideoStream& vs = video_stream(f.header().stream_id());
    std_msgs::msg::Header header;
    header.stamp = stamp(f.header());
    header.frame_id = frame("cam_" + camera_name(f.camera(), "main") + "_optical");
    warn_mirrored(f.mirrored());
    vs.info->publish(camera_info(f.intrinsics(), f.width(), f.height(), header));

    // The encoded frame as sent (Annex B, parameter sets on keyframes). `format` follows the
    // names Foxglove plays from a CompressedImage: "h264" / "h265".
    const bool h264 = f.format() == pb::PIXEL_FORMAT_H264_NAL, hevc = f.format() == pb::PIXEL_FORMAT_HEVC_NAL;
    if (video_passthrough_ && (h264 || hevc)) {
      auto& packet_pub = hevc ? vs.h265 : vs.h264;
      if (!packet_pub)
        packet_pub = create_publisher<sensor_msgs::msg::CompressedImage>(vs.base + (hevc ? "image/h265" : "image/h264"), 5);
      if (packet_pub->get_subscription_count() > 0) {
        sensor_msgs::msg::CompressedImage m;
        m.header = header;
        m.format = hevc ? "h265" : "h264";
        m.data.assign(f.data().begin(), f.data().end());
        packet_pub->publish(m);
      }
    }
    if (!vs.raw) return;
    // Decode only while somebody listens. Decoding has to start at a keyframe: subscribing to
    // the stream again makes the phone send one right away instead of at the next interval.
    if (vs.raw->get_subscription_count() == 0) {
      if (vs.decoding) vs.decoder.reset();
      vs.decoding = false;
      return;
    }
    if (!vs.decoding && !f.keyframe()) {
      try {
        client_->subscribe({f.header().stream_id()});
      } catch (const std::exception&) {
      }
    }
    vs.decoding = true;
    RgbImage img;
    if (!vs.decoder.decode(f, img)) return;
    auto m = std::make_unique<sensor_msgs::msg::Image>();
    m->header = header;
    m->width = img.width;
    m->height = img.height;
    m->encoding = "rgb8";
    m->step = img.width * 3;
    m->data = std::move(img.data);
    vs.raw->publish(std::move(m));
  }

  void on_depth(const pb::DepthFrame& f) {
    if (!accept(Via::Tcp)) return;
    std_msgs::msg::Header header;
    header.stamp = stamp(f.header());
    header.frame_id = frame("cam_" + camera_name(f.camera(), frames_.ar_camera()) + "_optical");
    warn_mirrored(f.mirrored());
    depth_info_pub_->publish(camera_info(f.intrinsics(), f.width(), f.height(), header));
    const bool want_depth = depth_pub_->get_subscription_count() > 0;
    const bool want_conf = depth_conf_pub_->get_subscription_count() > 0 && !f.confidence().empty();
    if (!want_depth && !want_conf) return;
    std::vector<uint8_t> depth, conf;
    try {
      decode_depth(f, depth, conf);
    } catch (const std::exception& e) {
      RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 5000, "depth frame dropped: %s", e.what());
      return;
    }
    if (want_depth) {
      auto m = std::make_unique<sensor_msgs::msg::Image>();
      m->header = header;
      m->width = f.width();
      m->height = f.height();
      m->encoding = "16UC1";   // millimetres, 0 = invalid (REP 118)
      m->is_bigendian = 0;
      m->step = f.width() * 2;
      m->data = std::move(depth);
      depth_pub_->publish(std::move(m));
    }
    if (want_conf && !conf.empty()) {
      auto m = std::make_unique<sensor_msgs::msg::Image>();
      m->header = header;
      m->width = f.width();
      m->height = f.height();
      m->encoding = "mono8";   // ARKit: 0 low, 1 medium, 2 high
      m->step = f.width();
      m->data = std::move(conf);
      depth_conf_pub_->publish(std::move(m));
    }
  }

  void on_health(const pb::DeviceHealth& h) {
    if (!ready_) return;
    const double t = mono();
    last_rx_ = last_udp_ = t;
    // The phone reports while its sensor streams are silent: the session is stopped, the link is fine.
    if (t - last_sample_ > kIdleAfter) flowing_ = false;
    {
      std::lock_guard<std::mutex> lk(state_mutex_);
      health_ = std::make_unique<pb::DeviceHealth>(h);
    }
    sensor_msgs::msg::BatteryState b;
    b.header.stamp = stamp(h.header());
    b.header.frame_id = frame("device");
    const float nan = std::numeric_limits<float>::quiet_NaN();
    b.voltage = b.temperature = b.current = b.charge = b.capacity = b.design_capacity = nan;
    b.percentage = h.battery_level() < 0 ? nan : h.battery_level();
    switch (h.battery_state()) {
      case pb::DeviceHealth::BATTERY_UNPLUGGED: b.power_supply_status = b.POWER_SUPPLY_STATUS_DISCHARGING; break;
      case pb::DeviceHealth::BATTERY_CHARGING: b.power_supply_status = b.POWER_SUPPLY_STATUS_CHARGING; break;
      case pb::DeviceHealth::BATTERY_FULL: b.power_supply_status = b.POWER_SUPPLY_STATUS_FULL; break;
      default: b.power_supply_status = b.POWER_SUPPLY_STATUS_UNKNOWN;
    }
    b.power_supply_health = h.thermal() >= pb::DeviceHealth::THERMAL_SERIOUS ? b.POWER_SUPPLY_HEALTH_OVERHEAT
                                                                           : b.POWER_SUPPLY_HEALTH_UNKNOWN;
    b.power_supply_technology = b.POWER_SUPPLY_TECHNOLOGY_LION;
    b.present = true;
    battery_pub_->publish(b);
  }

  void on_gap(const pb::Gap& g) {
    RCLCPP_INFO(get_logger(), "stream '%s' interrupted: %s", g.header().stream_id().c_str(), g.reason().c_str());
    std::lock_guard<std::mutex> lk(video_mutex_);
    auto it = video_.find(g.header().stream_id());
    if (it != video_.end()) it->second->decoder.reset();
  }

  // -- diagnostics -------------------------------------------------------------------

  void publish_diagnostics() {
    using diagnostic_msgs::msg::DiagnosticStatus;
    DiagnosticStatus st;
    auto kv = [&st](const std::string& k, const std::string& v) {
      diagnostic_msgs::msg::KeyValue e;
      e.key = k;
      e.value = v;
      st.values.push_back(e);
    };
    st.name = std::string(get_fully_qualified_name()) + ": phone";
    const bool connected = client_ && client_->connected();
    kv("connected", connected ? "true" : "false");
    kv("host", host_);
    if (!connected) {
      st.level = DiagnosticStatus::ERROR;
      st.message = "not connected";
    } else {
      std::lock_guard<std::mutex> lk(state_mutex_);
      st.hardware_id = device_.device_id();
      st.level = DiagnosticStatus::OK;
      st.message = "connected";
      kv("device_name", device_.device_name());
      kv("model", device_.model());
      kv("app_version", device_.app_version());
      kv("protocol_version", std::to_string(device_.protocol_version()));
      kv("clock_offset_ms", std::to_string(client_->clock_offset_ns() / 1e6));
      const double t = mono();
      // The tracking state comes with each pose: one from a while ago says nothing about now.
      const int tracking = t - last_pose_ <= kPoseGrace ? tracking_.load() : -1;
      if (pose_missing_) {
        kv("tracking", "no_pose");
        st.level = DiagnosticStatus::WARN;
        st.message = "AR tracking limited: no pose from the phone";
      } else if (tracking >= 0) {
        kv("tracking", tracking_name(tracking));
        if (tracking == pb::TRACKING_STATE_LIMITED || tracking == pb::TRACKING_STATE_NOT_AVAILABLE) {
          st.level = DiagnosticStatus::WARN;
          st.message = std::string("AR tracking ") + tracking_name(tracking);
        }
      }
      if (health_) {
        kv("thermal", thermal_name(health_->thermal()));
        kv("battery_level", std::to_string(health_->battery_level()));
        kv("low_power_mode", health_->low_power_mode() ? "true" : "false");
        kv("phone_pose_hz", std::to_string(health_->pose_hz()));
        kv("phone_imu_hz", std::to_string(health_->imu_hz()));
        kv("phone_video_fps", std::to_string(health_->video_fps()));
        kv("phone_depth_hz", std::to_string(health_->depth_hz()));
        kv("phone_video_kbps", std::to_string(health_->video_kbps()));
        kv("encoder_dropped", std::to_string(health_->encoder_dropped()));
        if (health_->thermal() >= pb::DeviceHealth::THERMAL_SERIOUS) {
          st.level = health_->thermal() == pb::DeviceHealth::THERMAL_CRITICAL ? DiagnosticStatus::ERROR : DiagnosticStatus::WARN;
          st.message = std::string("thermal state ") + thermal_name(health_->thermal());
        }
      }
      for (const auto& [id, s] : client_->stats()) {
        kv(id + ".received", std::to_string(s.count));
        kv(id + ".dropped", std::to_string(s.dropped));
      }
      char age[32];
      std::snprintf(age, sizeof age, "%.1f", t - last_rx_);
      kv("last_data_age_s", age);
      if (udp_blocked_) {
        if (st.level < DiagnosticStatus::WARN) st.level = DiagnosticStatus::WARN;
        st.message = "no IMU, pose or health data: UDP from the phone does not arrive";
      }
      // Samples were arriving and stopped, and no health report came after them either.
      bool sensors, pose;
      double health_period;
      expected(sensors, pose, health_period);
      const double silent = t - last_sample_;
      if (flowing_ && health_period > 0 && silent > std::max(2.0, 1.2 * health_period + 0.5)) {
        if (st.level < DiagnosticStatus::WARN) st.level = DiagnosticStatus::WARN;
        st.message = "no data for " + std::to_string(int(silent)) + " s";
      }
    }
    diagnostic_msgs::msg::DiagnosticArray arr;
    arr.header.stamp = now();
    arr.status.push_back(st);
    diag_pub_->publish(arr);
  }

  // -- phone parameters <-> ROS parameters -------------------------------------------

  struct PhoneParam {
    std::string key;                      // "rgb.exposure_mode", "session.mode", "imu.enabled"
    rclcpp::ParameterType type;
    bool read_only = false;
  };

  static rclcpp::ParameterType param_type(const pb::ParamSpec& spec) {
    switch (spec.kind()) {
      case pb::ParamSpec::KIND_BOOL: return rclcpp::PARAMETER_BOOL;
      case pb::ParamSpec::KIND_INT: return rclcpp::PARAMETER_INTEGER;
      case pb::ParamSpec::KIND_FLOAT: return rclcpp::PARAMETER_DOUBLE;
      case pb::ParamSpec::KIND_ENUM:
      case pb::ParamSpec::KIND_STRING: return rclcpp::PARAMETER_STRING;
      default: break;
    }
    switch (spec.current().v_case()) {
      case pb::Value::kB: return rclcpp::PARAMETER_BOOL;
      case pb::Value::kI: return rclcpp::PARAMETER_INTEGER;
      case pb::Value::kF: return rclcpp::PARAMETER_DOUBLE;
      default: return rclcpp::PARAMETER_STRING;
    }
  }

  static rclcpp::ParameterValue to_ros(const pb::Value& v, rclcpp::ParameterType type) {
    switch (type) {
      case rclcpp::PARAMETER_BOOL:
        return rclcpp::ParameterValue(v.v_case() == pb::Value::kI ? v.i() != 0 : v.b());
      case rclcpp::PARAMETER_INTEGER:
        return rclcpp::ParameterValue(v.v_case() == pb::Value::kF ? int64_t(std::llround(v.f())) : int64_t(v.i()));
      case rclcpp::PARAMETER_DOUBLE:
        return rclcpp::ParameterValue(v.v_case() == pb::Value::kI ? double(v.i()) : v.f());
      default:
        return rclcpp::ParameterValue(v.s());
    }
  }

  static std::string describe(const pb::ParamSpec& spec) {
    std::string d = spec.label();
    if (!spec.unit().empty()) d += " [" + spec.unit() + "]";
    if (spec.max() > spec.min()) d += ", range " + std::to_string(spec.min()) + " .. " + std::to_string(spec.max());
    if (spec.choices_size()) {
      d += ", one of:";
      for (const auto& c : spec.choices()) d += " " + c;
    }
    if (spec.apply() == pb::ParamSpec::APPLY_RESTART_SESSION) d += " (restarts the capture session)";
    if (spec.read_only()) d += " (read only)";
    return d;
  }

  // Current phone values keyed like PhoneParam::key.
  std::map<std::string, pb::Value> phone_values() const {
    std::map<std::string, pb::Value> out;
    const pb::DeviceConfig cfg = client_->config();
    pb::Value mode;
    mode.set_s(cfg.mode() == pb::SESSION_MODE_CAMERA ? "camera" : "ar");
    out["session.mode"] = mode;
    for (const auto& kv : cfg.session_params()) out["session." + kv.first] = kv.second;
    for (const auto& s : cfg.streams()) {
      pb::Value en;
      en.set_b(s.enabled());
      out[s.stream_id() + ".enabled"] = en;
      for (const auto& kv : s.params()) out[s.stream_id() + "." + kv.first] = kv.second;
    }
    return out;
  }

  void declare_one(const std::string& key, rclcpp::ParameterType type, const std::string& description, bool read_only,
                   const pb::Value& current) {
    const std::string name = ros_name(key);
    const rclcpp::ParameterValue phone_value = to_ros(current, type);
    phone_params_[name] = PhoneParam{key, type, read_only};
    if (has_parameter(name)) {   // reconnect: the phone's value wins
      set_from_phone(rclcpp::Parameter(name, phone_value));
      return;
    }
    rcl_interfaces::msg::ParameterDescriptor desc;
    desc.description = description;
    updating_from_phone_ = true;
    rclcpp::ParameterValue value;
    try {
      try {
        value = declare_parameter(name, phone_value, desc);
      } catch (const rclcpp::exceptions::InvalidParameterTypeException&) {
        RCLCPP_WARN(get_logger(), "start-up value for %s ignored: wrong type, the phone expects %s", name.c_str(),
                    rclcpp::to_string(type).c_str());
        value = declare_parameter(name, phone_value, desc, true);
      }
    } catch (const std::exception& e) {
      updating_from_phone_ = false;
      phone_params_.erase(name);
      RCLCPP_WARN(get_logger(), "parameter %s: %s", name.c_str(), e.what());
      return;
    }
    updating_from_phone_ = false;
    // A value given at start-up (launch file, YAML, -p) is sent to the phone.
    if (!read_only && value != phone_value) startup_overrides_.push_back(rclcpp::Parameter(name, value));
  }

  void declare_phone_parameters() {
    const pb::Capabilities& caps = client_->capabilities();
    const auto values = phone_values();
    auto current = [&values](const std::string& key, const pb::Value& fallback) {
      auto it = values.find(key);
      return it == values.end() ? fallback : it->second;
    };
    startup_overrides_.clear();
    bool has_mode = false;
    for (const auto& spec : caps.session_params()) {
      const std::string key = "session." + spec.key();
      has_mode = has_mode || spec.key() == "mode";
      declare_one(key, spec.key() == "mode" ? rclcpp::PARAMETER_STRING : param_type(spec), describe(spec), spec.read_only(),
                  current(key, spec.current()));
    }
    if (!has_mode) declare_one("session.mode", rclcpp::PARAMETER_STRING, "Session mode, one of: ar camera", false,
                               values.at("session.mode"));
    for (const auto& stream : caps.streams()) {
      pb::Value off;
      off.set_b(false);
      declare_one(stream.stream_id() + ".enabled", rclcpp::PARAMETER_BOOL, "Stream '" + stream.stream_id() + "' enabled",
                  false, current(stream.stream_id() + ".enabled", off));
      for (const auto& spec : stream.params()) {
        const std::string key = stream.stream_id() + "." + spec.key();
        declare_one(key, param_type(spec), describe(spec), spec.read_only(), current(key, spec.current()));
      }
    }
    for (const auto& p : startup_overrides_) {
      auto r = send_to_phone(p);
      if (!r.successful) RCLCPP_WARN(get_logger(), "start-up value for %s not applied: %s", p.get_name().c_str(), r.reason.c_str());
    }
    startup_overrides_.clear();
  }

  void set_from_phone(const rclcpp::Parameter& p) {
    updating_from_phone_ = true;
    try {
      if (get_parameter(p.get_name()).get_parameter_value() != p.get_parameter_value()) set_parameter(p);
    } catch (const std::exception& e) {
      RCLCPP_WARN(get_logger(), "parameter %s: %s", p.get_name().c_str(), e.what());
    }
    updating_from_phone_ = false;
  }

  void sync_parameters_from_phone() {
    if (!client_) return;
    const auto values = phone_values();
    const uint64_t heard = heard_version_;
    for (auto it = pending_.begin(); it != pending_.end();) it = it->second.version > heard ? std::next(it) : pending_.erase(it);
    for (const auto& [name, pp] : phone_params_) {
      if (auto pending = pending_.find(pp.key); pending != pending_.end()) {
        if (pending->second.confirmed) set_from_phone(rclcpp::Parameter(name, to_ros(*pending->second.confirmed, pp.type)));
        continue;
      }
      auto it = values.find(pp.key);
      if (it != values.end()) set_from_phone(rclcpp::Parameter(name, to_ros(it->second, pp.type)));
    }
  }

  rcl_interfaces::msg::SetParametersResult send_to_phone(const rclcpp::Parameter& p) {
    rcl_interfaces::msg::SetParametersResult result;
    result.successful = false;
    auto it = phone_params_.find(p.get_name());
    if (it == phone_params_.end()) {
      result.reason = "unknown phone parameter";
      return result;
    }
    const PhoneParam& pp = it->second;
    if (pp.read_only) {
      result.reason = "read-only on the phone";
      return result;
    }
    if (!client_ || !client_->connected()) {
      result.reason = "not connected to the phone";
      return result;
    }
    auto set = [&]() -> pb::ConfigResult {
      switch (p.get_type()) {
        case rclcpp::PARAMETER_BOOL: return client_->set(pp.key, p.as_bool());
        case rclcpp::PARAMETER_INTEGER:
          return pp.type == rclcpp::PARAMETER_DOUBLE ? client_->set(pp.key, double(p.as_int())) : client_->set(pp.key, int64_t(p.as_int()));
        case rclcpp::PARAMETER_DOUBLE: return client_->set(pp.key, p.as_double());
        case rclcpp::PARAMETER_STRING: return client_->set(pp.key, p.as_string());
        default: throw std::runtime_error("unsupported parameter type");
      }
    };
    using Field = pb::ConfigResult::FieldResult;
    try {
      pb::ConfigResult r;
      for (int attempt = 0; attempt < 2; ++attempt) {
        r = set();
        // "config_version" rejected = the phone's settings changed since we last heard. The
        // client took the current version from the reply, so one more try goes through.
        const bool stale = std::any_of(r.fields().begin(), r.fields().end(), [](const Field& f) {
          return f.key() == "config_version" && f.status() == Field::STATUS_REJECTED;
        });
        if (!stale) break;
      }
      for (const auto& f : r.fields()) {
        if (f.status() == Field::STATUS_REJECTED) {
          result.reason = "rejected by the phone: " + f.key() + (f.reason().empty() ? "" : " (" + f.reason() + ")");
          return result;
        }
      }
      // The reply carries the value now in effect (clamped, if the phone clamped it). The
      // configuration that contains it is announced once the phone has applied the change.
      Pending pending{r.config_version(), std::nullopt};
      bool clamped = false;
      for (const auto& f : r.fields()) {
        if (f.key() != pp.key) continue;
        if (f.has_effective()) pending.confirmed = f.effective();
        clamped = clamped || f.status() == Field::STATUS_CLAMPED;
      }
      if (clamped && pending.confirmed) {
        // Only in the log: rclcpp drops the reason of a successful set.
        RCLCPP_WARN(get_logger(), "%s: the phone set %s (asked for %s)", p.get_name().c_str(),
                    rclcpp::to_string(to_ros(*pending.confirmed, pp.type)).c_str(), p.value_to_string().c_str());
      }
      pending_[pp.key] = std::move(pending);
      applying_until_ = std::chrono::steady_clock::now() + kApplyTime;
      config_dirty_ = true;
      result.successful = true;
    } catch (const std::exception& e) {
      result.reason = e.what();
    }
    return result;
  }

  rcl_interfaces::msg::SetParametersResult on_set_parameters(const std::vector<rclcpp::Parameter>& params) {
    rcl_interfaces::msg::SetParametersResult ok;
    ok.successful = true;
    if (updating_from_phone_) return ok;
    for (const auto& p : params) {
      if (p.get_name().rfind("phone.", 0) != 0) continue;
      auto r = send_to_phone(p);
      if (!r.successful) return r;
    }
    return ok;
  }

  // -- members -----------------------------------------------------------------------

  std::string host_, client_name_, model_override_, frame_prefix_, stamp_source_;
  int port_ = 7420;
  bool publish_tf_ = true, publish_static_tf_ = true, auto_start_ = true, stop_on_shutdown_ = false;
  bool video_passthrough_ = true, video_decode_ = true;
  double reconnect_period_ = 2.0, time_sync_period_ = 60.0, watchdog_timeout_ = 15.0;

  std::unique_ptr<imuninn::Client> client_;
  std::atomic<bool> lost_{false}, ready_{false}, config_dirty_{false}, warned_mirrored_{false};
  // Phone keys this node has just set: the config version that carries the change and the value
  // the phone confirmed in its reply. The phone applies a change before it announces its new
  // configuration (an iPhone switching to camera mode takes about nine seconds and answers no
  // request meanwhile). Until that version is announced the parameter shows the confirmed value,
  // not the older configuration this node still has.
  struct Pending {
    uint64_t version;
    std::optional<pb::Value> confirmed;
  };
  std::map<std::string, Pending> pending_;
  std::atomic<uint64_t> heard_version_{0};   // config version of the last configuration the phone sent
  // Link state, on the steady clock in seconds (0: nothing since this connection began).
  std::atomic<double> last_rx_{0.0};       // anything from the phone
  std::atomic<double> last_sample_{0.0};   // a sample of a sensor stream
  std::atomic<double> last_udp_{0.0}, last_tcp_{0.0}, first_tcp_{0.0};
  std::atomic<double> last_pose_{0.0};     // a pose sample, whatever its tracking state
  std::atomic<bool> flowing_{false};       // sensor streams are arriving, as far as this node knows
  std::atomic<bool> udp_blocked_{false};
  double connected_at_ = 0.0;
  static constexpr double kUdpGrace = 5.0;    // seconds of frames without one UDP datagram
  static constexpr double kIdleAfter = 0.5;   // a health report this long after the last sample
  static constexpr double kPoseGrace = 2.0;   // seconds of other samples without one pose
  bool pose_wanted_ = false, pose_missing_ = false;   // (timer callbacks only)
  double pose_wait_from_ = 0.0;
  std::atomic<int> tracking_{-1};
  std::chrono::steady_clock::time_point next_connect_{}, last_time_sync_{};
  // A phone may take this long over a change and not answer meanwhile; about 9 s were measured.
  static constexpr std::chrono::seconds kApplyTime{20};
  std::chrono::steady_clock::time_point applying_until_{};   // the phone may be busy with a change until then

  mutable std::mutex state_mutex_;
  pb::DeviceInfo device_;
  FrameConverter frames_;
  std::unique_ptr<pb::DeviceHealth> health_;

  std::mutex video_mutex_;
  std::map<std::string, std::unique_ptr<VideoStream>> video_;

  bool updating_from_phone_ = false;
  std::map<std::string, PhoneParam> phone_params_;
  std::vector<rclcpp::Parameter> startup_overrides_;

  rclcpp::Publisher<sensor_msgs::msg::Imu>::SharedPtr imu_pub_;
  rclcpp::Publisher<sensor_msgs::msg::MagneticField>::SharedPtr mag_pub_;
  rclcpp::Publisher<geometry_msgs::msg::PoseStamped>::SharedPtr pose_pub_;
  rclcpp::Publisher<sensor_msgs::msg::BatteryState>::SharedPtr battery_pub_;
  rclcpp::Publisher<diagnostic_msgs::msg::DiagnosticArray>::SharedPtr diag_pub_;
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr depth_pub_, depth_conf_pub_;
  rclcpp::Publisher<sensor_msgs::msg::CameraInfo>::SharedPtr depth_info_pub_;
  std::unique_ptr<tf2_ros::TransformBroadcaster> tf_broadcaster_;
  std::unique_ptr<tf2_ros::StaticTransformBroadcaster> static_tf_broadcaster_;
  std::vector<rclcpp::Service<Trigger>::SharedPtr> services_;
  rclcpp::node_interfaces::OnSetParametersCallbackHandle::SharedPtr param_callback_;
  rclcpp::TimerBase::SharedPtr timer_, diag_timer_;
};

}  // namespace imuninn_ros

int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<imuninn_ros::ImuninnNode>());
  rclcpp::shutdown();
  return 0;
}
