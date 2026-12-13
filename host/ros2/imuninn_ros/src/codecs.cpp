#include "imuninn_ros/codecs.hpp"

#include <cstring>
#include <stdexcept>

#include <lz4.h>
#ifdef IMUNINN_ROS_HAVE_ZSTD
#include <zstd.h>
#endif

extern "C" {
#include <libavcodec/avcodec.h>
#include <libavutil/imgutils.h>
#include <libswscale/swscale.h>
}

namespace imuninn_ros {

namespace {

uint32_t u32le(const uint8_t* p) { return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24; }

std::vector<uint8_t> plane(const std::string& in, pb::DepthCompression compression, size_t expected) {
  switch (compression) {
    case pb::DEPTH_COMPRESSION_NONE:
      if (in.size() != expected) throw std::runtime_error("depth plane has the wrong size");
      return std::vector<uint8_t>(in.begin(), in.end());
    case pb::DEPTH_COMPRESSION_LZ4:
      return apple_lz4_decode(in, expected);
    case pb::DEPTH_COMPRESSION_ZSTD: {
#ifdef IMUNINN_ROS_HAVE_ZSTD
      std::vector<uint8_t> out(expected);
      size_t n = ZSTD_decompress(out.data(), out.size(), in.data(), in.size());
      if (ZSTD_isError(n) || n != expected) throw std::runtime_error("zstd depth decode failed");
      return out;
#else
      throw std::runtime_error("zstd depth needs libzstd at build time");
#endif
    }
    default:
      throw std::runtime_error("unknown depth compression");
  }
}

}  // namespace

std::vector<uint8_t> apple_lz4_decode(const std::string& in, size_t expected) {
  const auto* buf = reinterpret_cast<const uint8_t*>(in.data());
  const size_t n = in.size();
  std::vector<uint8_t> out(expected);  // allocated once: later blocks reference earlier output
  size_t pos = 0, i = 0;
  while (i + 4 <= n) {
    if (!std::memcmp(buf + i, "bv4$", 4)) break;
    if (!std::memcmp(buf + i, "bv41", 4)) {
      if (i + 12 > n) throw std::runtime_error("truncated LZ4 block header");
      const size_t dsize = u32le(buf + i + 4), csize = u32le(buf + i + 8);
      i += 12;
      if (i + csize > n || pos + dsize > expected) throw std::runtime_error("LZ4 block exceeds the frame");
      // Apple keeps the LZ4 window across blocks: up to 64 KiB of earlier output is the dictionary.
      const size_t dict = pos < 65536 ? pos : 65536;
      int r = LZ4_decompress_safe_usingDict(reinterpret_cast<const char*>(buf + i),
                                            reinterpret_cast<char*>(out.data() + pos), int(csize), int(dsize),
                                            reinterpret_cast<const char*>(out.data() + pos - dict), int(dict));
      if (r < 0 || size_t(r) != dsize) throw std::runtime_error("LZ4 block decode failed");
      pos += dsize;
      i += csize;
    } else if (!std::memcmp(buf + i, "bv4-", 4)) {
      if (i + 8 > n) throw std::runtime_error("truncated raw block header");
      const size_t size = u32le(buf + i + 4);
      i += 8;
      if (i + size > n || pos + size > expected) throw std::runtime_error("raw block exceeds the frame");
      std::memcpy(out.data() + pos, buf + i, size);
      pos += size;
      i += size;
    } else {
      throw std::runtime_error("unexpected Apple LZ4 block magic");
    }
  }
  if (pos != expected) throw std::runtime_error("depth plane decoded to the wrong size");
  return out;
}

void decode_depth(const pb::DepthFrame& f, std::vector<uint8_t>& depth, std::vector<uint8_t>& confidence) {
  const size_t px = size_t(f.width()) * f.height();
  if (px == 0) throw std::runtime_error("empty depth frame");
  depth = plane(f.depth_mm(), f.compression(), px * 2);
  if (f.confidence().empty()) confidence.clear();
  else confidence = plane(f.confidence(), f.compression(), px);
}

struct VideoDecoder::Impl {
  AVCodecContext* ctx = nullptr;
  AVCodecID codec = AV_CODEC_ID_NONE;
  AVPacket* pkt = av_packet_alloc();
  AVFrame* frame = av_frame_alloc();
  SwsContext* sws = nullptr;
  bool waiting_for_keyframe = true;

  ~Impl() {
    close();
    av_packet_free(&pkt);
    av_frame_free(&frame);
  }
  void close() {
    if (ctx) avcodec_free_context(&ctx);
    if (sws) sws_freeContext(sws), sws = nullptr;
    waiting_for_keyframe = true;
  }
  bool open(AVCodecID id) {
    close();
    const AVCodec* c = avcodec_find_decoder(id);
    if (!c) return false;
    ctx = avcodec_alloc_context3(c);
    if (!ctx) return false;
    ctx->flags |= AV_CODEC_FLAG_LOW_DELAY;   // one picture out per access unit in
    ctx->thread_type = FF_THREAD_SLICE;      // frame threading would add a frame of delay per thread
    if (avcodec_open2(ctx, c, nullptr) < 0) {
      avcodec_free_context(&ctx);
      return false;
    }
    codec = id;
    return true;
  }
};

VideoDecoder::VideoDecoder() : impl_(new Impl) {}
VideoDecoder::~VideoDecoder() = default;

void VideoDecoder::reset() { impl_->close(); }

bool VideoDecoder::decode(const pb::VideoFrame& f, RgbImage& out) {
  AVCodecID id = f.format() == pb::PIXEL_FORMAT_H264_NAL   ? AV_CODEC_ID_H264
                 : f.format() == pb::PIXEL_FORMAT_HEVC_NAL ? AV_CODEC_ID_HEVC
                                                           : AV_CODEC_ID_NONE;
  if (id == AV_CODEC_ID_NONE || f.data().empty()) return false;
  Impl& d = *impl_;
  if ((!d.ctx || d.codec != id) && !d.open(id)) return false;
  if (d.waiting_for_keyframe && !f.keyframe()) return false;
  d.waiting_for_keyframe = false;

  if (av_new_packet(d.pkt, int(f.data().size())) < 0) return false;
  std::memcpy(d.pkt->data, f.data().data(), f.data().size());
  int r = avcodec_send_packet(d.ctx, d.pkt);
  av_packet_unref(d.pkt);
  if (r < 0) {
    reset();
    return false;
  }
  bool got = false;
  while (avcodec_receive_frame(d.ctx, d.frame) == 0) {  // keep the newest picture
    const int w = d.frame->width, h = d.frame->height;
    d.sws = sws_getCachedContext(d.sws, w, h, AVPixelFormat(d.frame->format), w, h, AV_PIX_FMT_RGB24,
                                 SWS_BILINEAR, nullptr, nullptr, nullptr);
    if (!d.sws) continue;
    out.width = uint32_t(w);
    out.height = uint32_t(h);
    out.data.resize(size_t(w) * h * 3);
    uint8_t* dst[4] = {out.data.data(), nullptr, nullptr, nullptr};
    int stride[4] = {3 * w, 0, 0, 0};
    sws_scale(d.sws, d.frame->data, d.frame->linesize, 0, h, dst, stride);
    got = true;
  }
  return got;
}

}  // namespace imuninn_ros
