// Payload decoders for the C++ node: DepthFrame (uint16 mm, Apple LZ4 framing) and
// H.264 / HEVC VideoFrame (libavcodec).
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "imuninn.pb.h"

namespace imuninn_ros {

namespace pb = ::imuninn::v1;

// Apple COMPRESSION_LZ4 stream ("bv41" / "bv4-" blocks, "bv4$" end) -> raw bytes.
// `expected` is the decoded size (width * height * bytes per pixel). Throws std::runtime_error.
std::vector<uint8_t> apple_lz4_decode(const std::string& in, size_t expected);

// DepthFrame -> depth (uint16 little-endian millimetres, row-major, native orientation) and
// confidence (uint8, empty if the phone sent none). Throws std::runtime_error.
void decode_depth(const pb::DepthFrame& frame, std::vector<uint8_t>& depth, std::vector<uint8_t>& confidence);

struct RgbImage {
  uint32_t width = 0, height = 0;
  std::vector<uint8_t> data;  // rgb8, row-major, step = 3 * width
};

// Feeds Annex-B access units to libavcodec. Frames before the first keyframe are skipped.
class VideoDecoder {
 public:
  VideoDecoder();
  ~VideoDecoder();
  VideoDecoder(const VideoDecoder&) = delete;
  VideoDecoder& operator=(const VideoDecoder&) = delete;

  // True when `out` holds a decoded picture. Unsupported format or decoder error -> false.
  bool decode(const pb::VideoFrame& frame, RgbImage& out);
  // Drop decoder state and wait for the next keyframe (after a gap or when decoding resumes).
  void reset();

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

}  // namespace imuninn_ros
