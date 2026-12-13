// Pure camera mode (§4.2 "两种模式"): AVCaptureSession with lens choice, no pose.
//
// Front lens + depth (protocol v9): the session switches to the TrueDepth camera and adds an
// AVCaptureDepthDataOutput. The depth map is registered to the front camera image and goes out
// on the existing "depth" stream with camera = "front". It cannot run with the back cameras or
// with ARKit (one capture session, one camera), so there is no pose and no LiDAR depth with it.
import AVFoundation
import CoreMedia
import Foundation
import os
import simd

public enum Lens: String, CaseIterable {
  case wide, ultraWide = "ultra_wide", telephoto, front

  var deviceType: AVCaptureDevice.DeviceType {
    switch self {
    case .wide, .front: return .builtInWideAngleCamera
    case .ultraWide: return .builtInUltraWideCamera
    case .telephoto: return .builtInTelephotoCamera
    }
  }
  var position: AVCaptureDevice.Position { self == .front ? .front : .back }

  public static func available() -> [Lens] {
    allCases.filter { AVCaptureDevice.default($0.deviceType, for: .video, position: $0.position) != nil }
  }
}

/// One TrueDepth frame: Float32 metres, with the intrinsics of the image it is registered to.
public struct CameraDepthFrame {
  public let depthMap: CVPixelBuffer
  public let timeSeconds: Double
  public let intrinsics: simd_float3x3      // at `referenceSize`; scale to the depth map's size
  public let referenceSize: CGSize
  public let mirrored: Bool
}

public struct CameraFrame {
  public let pixelBuffer: CVPixelBuffer
  public let timeSeconds: Double
  public let intrinsics: simd_float3x3?
}

public final class CameraSource: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate, AVCaptureDepthDataOutputDelegate {
  public let session = AVCaptureSession()
  private let output = AVCaptureVideoDataOutput()
  private let queue = DispatchQueue(label: "imuninn.camera", qos: .userInteractive)
  private var device: AVCaptureDevice?
  public private(set) var running = false
  public private(set) var lens: Lens = .wide
  /// Whether the video data output mirrors its buffers (read back after configuring; front camera).
  public private(set) var mirrored = false
  public private(set) var formatId = ""
  public var onFrame: ((CameraFrame) -> Void)?
  private let depthOutput = AVCaptureDepthDataOutput()
  private let depthQueue = DispatchQueue(label: "imuninn.camera.depth", qos: .userInitiated)
  /// Depth is being captured (front lens on a TrueDepth phone, depth stream on).
  public private(set) var depthEnabled = false
  private var depthMirrored = false
  /// Latest video intrinsics and image size, the fallback when a depth frame has no calibration.
  private let videoIntrinsics = OSAllocatedUnfairLock<(k: simd_float3x3, size: CGSize)?>(initialState: nil)
  /// Called on the depth queue with each TrueDepth frame.
  public var onDepth: ((CameraDepthFrame) -> Void)?
  /// Why depth could not start, for Status.lastError.
  public var onError: ((String) -> Void)?

  /// The front TrueDepth camera exists (Face ID iPhones and iPads).
  public static var trueDepthSupported: Bool {
    AVCaptureDevice.default(.builtInTrueDepthCamera, for: .video, position: .front) != nil
  }
  public private(set) var frameCount: UInt64 = 0

  /// Format ids "WxH@fps" for a lens (deduplicated, highest fps per resolution kept first).
  public static func formats(for lens: Lens) -> [String] {
    guard let dev = AVCaptureDevice.default(lens.deviceType, for: .video, position: lens.position) else { return [] }
    var seen = Set<String>()
    var ids: [String] = []
    for f in dev.formats {
      let desc = CMVideoFormatDescriptionGetDimensions(f.formatDescription)
      let sub = CMFormatDescriptionGetMediaSubType(f.formatDescription)
      guard sub == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange else { continue }
      guard desc.width <= 1920 * 2 else { continue }      // keep the list sane; 4K is enough
      for r in f.videoSupportedFrameRateRanges {
        let fps = Int(r.maxFrameRate)
        guard [30, 60, 120].contains(fps) else { continue }
        let id = "\(desc.width)x\(desc.height)@\(fps)"
        if !seen.contains(id) { seen.insert(id); ids.append(id) }
      }
    }
    return ids.sorted { a, b in
      let (aw, af) = parse(a), (bw, bf) = parse(b)
      return aw == bw ? af > bf : aw < bw
    }
  }

  private static func parse(_ id: String) -> (Int, Int) {
    let parts = id.split(separator: "@")
    let w = Int(parts.first?.split(separator: "x").first ?? "0") ?? 0
    let f = Int(parts.last ?? "0") ?? 0
    return (w, f)
  }

  public func start(lens: Lens, formatId: String?, camera: CameraSettings, depth: Bool = false, filteredDepth: Bool = false) {
    stop()
    // Depth comes from the TrueDepth camera, which is the front camera plus the IR projector / sensor.
    let wantDepth = depth && lens == .front && Self.trueDepthSupported
    let deviceType: AVCaptureDevice.DeviceType = wantDepth ? .builtInTrueDepthCamera : lens.deviceType
    guard let dev = AVCaptureDevice.default(deviceType, for: .video, position: lens.position),
          let input = try? AVCaptureDeviceInput(device: dev) else {
      NSLog("[imuninn] camera \(lens) unavailable")
      onError?("camera \(lens.rawValue) unavailable")
      return
    }
    self.lens = lens
    device = dev
    session.beginConfiguration()
    session.sessionPreset = .inputPriority
    session.inputs.forEach { session.removeInput($0) }
    session.outputs.forEach { session.removeOutput($0) }
    session.addInput(input)
    output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarFullRange]
    output.alwaysDiscardsLateVideoFrames = true
    output.setSampleBufferDelegate(self, queue: queue)
    if session.canAddOutput(output) { session.addOutput(output) }
    if let conn = output.connection(with: .video), conn.isCameraIntrinsicMatrixDeliverySupported {
      conn.isCameraIntrinsicMatrixDeliveryEnabled = true
    }
    depthEnabled = false
    if wantDepth, session.canAddOutput(depthOutput) {
      session.addOutput(depthOutput)
      depthOutput.isFilteringEnabled = filteredDepth   // fills holes and smooths over time
      depthOutput.alwaysDiscardsLateDepthData = true
      depthOutput.setDelegate(self, callbackQueue: depthQueue)
      depthEnabled = true
    }
    session.commitConfiguration()
    mirrored = output.connection(with: .video)?.isVideoMirrored ?? false   // reported per frame (VideoFrame.mirrored)
    if depthEnabled, let dc = depthOutput.connection(with: .depthData) {
      // Keep the depth map and the picture the same way round.
      if dc.isVideoMirroringSupported {
        dc.automaticallyAdjustsVideoMirroring = false
        dc.isVideoMirrored = mirrored
      }
      depthMirrored = dc.isVideoMirrored
    }

    do {
      try dev.lockForConfiguration()
      if let id = formatId, let f = Self.pick(dev, id, needDepth: depthEnabled) {
        dev.activeFormat = f.format
        dev.activeVideoMinFrameDuration = CMTime(value: 1, timescale: CMTimeScale(f.fps))
        dev.activeVideoMaxFrameDuration = CMTime(value: 1, timescale: CMTimeScale(f.fps))
        self.formatId = id
      } else {
        let d = CMVideoFormatDescriptionGetDimensions(dev.activeFormat.formatDescription)
        self.formatId = "\(d.width)x\(d.height)@\(Int(dev.activeFormat.videoSupportedFrameRateRanges.first?.maxFrameRate ?? 30))"
      }
      if depthEnabled {
        // Largest Float32 depth format the video format offers (640x480 on current iPhones).
        let depthFormats = dev.activeFormat.supportedDepthDataFormats.filter {
          CMFormatDescriptionGetMediaSubType($0.formatDescription) == kCVPixelFormatType_DepthFloat32
        }
        if let best = depthFormats.max(by: {
          CMVideoFormatDescriptionGetDimensions($0.formatDescription).width < CMVideoFormatDescriptionGetDimensions($1.formatDescription).width
        }) {
          dev.activeDepthDataFormat = best
        } else if dev.activeFormat.supportedDepthDataFormats.isEmpty {
          onError?("the camera format \(self.formatId) has no TrueDepth depth; pick another rgb.camera_format")
        }
      }
      dev.unlockForConfiguration()
    } catch {
      NSLog("[imuninn] camera config failed: \(error)")
    }
    CameraControl.applyAll(camera, to: dev, connection: output.connection(with: .video), cameraMode: true)
    running = true
    queue.async { self.session.startRunning() }
  }

  public var captureDevice: AVCaptureDevice? { device }
  /// The video connection, for the actual stabilization mode (CameraState.stabilization).
  public var videoConnection: AVCaptureConnection? { output.connection(with: .video) }

  public func applyCamera(key: String, _ s: CameraSettings) {
    guard let d = device else { return }
    CameraControl.apply(key: key, s, to: d, connection: output.connection(with: .video), cameraMode: true)
  }

  /// The device format for an id "WxH@fps". With `needDepth`, a format of that size that also
  /// delivers depth is preferred (several formats can share a size); otherwise the first match.
  private static func pick(_ dev: AVCaptureDevice, _ id: String, needDepth: Bool = false) -> (format: AVCaptureDevice.Format, fps: Int)? {
    let (w, fps) = parse(id)
    let h = Int(id.split(separator: "@").first?.split(separator: "x").last ?? "0") ?? 0
    var fallback: AVCaptureDevice.Format?
    for f in dev.formats {
      let d = CMVideoFormatDescriptionGetDimensions(f.formatDescription)
      guard Int(d.width) == w, Int(d.height) == h,
            CMFormatDescriptionGetMediaSubType(f.formatDescription) == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange,
            f.videoSupportedFrameRateRanges.contains(where: { Int($0.maxFrameRate) >= fps }) else { continue }
      if !needDepth || !f.supportedDepthDataFormats.isEmpty { return (f, fps) }
      if fallback == nil { fallback = f }
    }
    return fallback.map { ($0, fps) }
  }


  public func stop() {
    guard running else { return }
    running = false
    depthEnabled = false
    session.stopRunning()
  }

  public func depthDataOutput(_ output: AVCaptureDepthDataOutput, didOutput depthData: AVDepthData, timestamp: CMTime,
                              connection: AVCaptureConnection) {
    // TrueDepth delivers disparity or depth depending on the format: always hand on Float32 metres.
    let d = depthData.depthDataType == kCVPixelFormatType_DepthFloat32
      ? depthData : depthData.converting(toDepthDataType: kCVPixelFormatType_DepthFloat32)
    let k: simd_float3x3
    let ref: CGSize
    if let cal = d.cameraCalibrationData {
      k = cal.intrinsicMatrix
      ref = cal.intrinsicMatrixReferenceDimensions
    } else if let v = videoIntrinsics.withLock({ $0 }) {
      // No calibration with this frame: the depth map is registered to the video image, so the
      // video frame's intrinsics (scaled to the depth size by the caller) describe it as well.
      k = v.k
      ref = v.size
    } else {
      return
    }
    onDepth?(CameraDepthFrame(depthMap: d.depthDataMap, timeSeconds: timestamp.seconds,
                              intrinsics: k, referenceSize: ref, mirrored: depthMirrored))
  }

  public func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
    guard let pb = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
    frameCount &+= 1
    var k: simd_float3x3? = nil
    if let att = CMGetAttachment(sampleBuffer, key: kCMSampleBufferAttachmentKey_CameraIntrinsicMatrix, attachmentModeOut: nil) as? Data,
       att.count == MemoryLayout<simd_float3x3>.size {
      k = att.withUnsafeBytes { $0.load(as: simd_float3x3.self) }
      if depthEnabled, let k {
        let size = CGSize(width: CVPixelBufferGetWidth(pb), height: CVPixelBufferGetHeight(pb))
        videoIntrinsics.withLock { $0 = (k, size) }
      }
    }
    onFrame?(CameraFrame(pixelBuffer: pb, timeSeconds: CMSampleBufferGetPresentationTimeStamp(sampleBuffer).seconds, intrinsics: k))
  }
}
