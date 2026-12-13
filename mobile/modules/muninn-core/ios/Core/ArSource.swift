// ARKit world-tracking source: pose + intrinsics every frame (§5.1, §5.4).
import ARKit
import AVFoundation
import Foundation
import simd

public struct VideoFormatChoice {
  public let id: String        // "1920x1440@60"
  public let format: ARConfiguration.VideoFormat
}

public final class ArSource: NSObject, ARSessionDelegate {
  public static let poseStreamId = "ar_pose"

  /// Replaced after every stop (see stop()); touched on the session manager's queue. The preview
  /// picks up the new one through sessionReplacedNotification.
  public private(set) var session = ARSession()
  private let delegateQueue = DispatchQueue(label: "imuninn.ar", qos: .userInteractive)
  private var seq: UInt64 = 0
  public private(set) var running = false
  public private(set) var trackingState: ARCamera.TrackingState = .notAvailable
  public private(set) var lastFrameTime: TimeInterval = 0
  public private(set) var frameCount: UInt64 = 0

  public var onPose: ((MnPoseSample) -> Void)?
  /// Captured image for the video pipeline. The buffer must be consumed promptly (§8.5).
  public var onImage: ((CVPixelBuffer, Double, simd_float3x3) -> Void)?
  /// LiDAR depth (metres, Float32) + confidence (uint8) + camera intrinsics at image resolution.
  public var onDepth: ((CVPixelBuffer, CVPixelBuffer?, Double, simd_float3x3, CGSize) -> Void)?
  public private(set) var depthEnabled = false
  public private(set) var depthSmoothed = false
  public var onTracking: ((ARCamera.TrackingState) -> Void)?
  /// Session failure text (shown on the phone and sent as SessionState.last_error).
  public var onError: ((String) -> Void)?

  public private(set) var videoFormatId: String
  /// Configuration the session is running with, kept so runtime changes can re-run it.
  /// Touched only on the session manager's queue (start / applyCamera / stop).
  private var configuration: ARWorldTrackingConfiguration?

  public override init() {
    videoFormatId = Self.videoFormats().first?.id ?? ""
    super.init()
    session.delegate = self
    session.delegateQueue = delegateQueue
  }

  public static let sessionReplacedNotification = Notification.Name("imuninn.arSessionReplaced")

  public static var supported: Bool { ARWorldTrackingConfiguration.isSupported }
  public static var depthSupported: Bool { ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) }

  public static func videoFormats() -> [VideoFormatChoice] {
    guard supported else { return [] }
    var seen = Set<String>()
    return ARWorldTrackingConfiguration.supportedVideoFormats.compactMap { f in
      let id = "\(Int(f.imageResolution.width))x\(Int(f.imageResolution.height))@\(f.framesPerSecond)"
      guard !seen.contains(id) else { return nil }
      seen.insert(id)
      return VideoFormatChoice(id: id, format: f)
    }
  }

  // MARK: control

  public func start(videoFormatId: String?, camera: CameraSettings,
                    depth: Bool = false, smoothedDepth: Bool = false) {
    let config = ARWorldTrackingConfiguration()
    depthEnabled = depth && Self.depthSupported
    depthSmoothed = smoothedDepth
    if depthEnabled {
      config.frameSemantics.insert(smoothedDepth ? .smoothedSceneDepth : .sceneDepth)
    }
    if let id = videoFormatId, let choice = Self.videoFormats().first(where: { $0.id == id }) {
      config.videoFormat = choice.format
      self.videoFormatId = id
    }
    config.isAutoFocusEnabled = camera.focusMode == "auto"
    config.worldAlignment = .gravity
    seq = 0
    running = true
    configuration = config
    session.run(config, options: [.resetTracking, .removeExistingAnchors])
    applyCamera(camera)
  }

  /// iOS 16+: the capture device ARKit is using (§5.1). Zoom/HDR/stabilization are ARKit's.
  public var captureDevice: AVCaptureDevice? {
    if #available(iOS 16.0, *) { return ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera }
    return nil
  }

  public func applyCamera(_ s: CameraSettings) {
    guard let d = captureDevice else { return }
    CameraControl.applyAll(s, to: d, connection: nil, cameraMode: false)
  }

  public func applyCamera(key: String, _ s: CameraSettings) {
    if key == "focus_mode", setAutoFocus(s) { return }
    guard let d = captureDevice else { return }
    CameraControl.apply(key: key, s, to: d, connection: nil, cameraMode: false)
  }

  /// ARKit owns autofocus through `isAutoFocusEnabled`; writing only the capture device leaves
  /// the configuration and the device disagreeing (ARKit can switch AF back on). When
  /// rgb.focus_mode crosses auto <-> locked/manual, re-run the session with the new flag and
  /// no options, so tracking and anchors (the pose) are kept, then re-apply every camera
  /// setting on the device. Returns false when the AF flag is unchanged (direct device path).
  private func setAutoFocus(_ s: CameraSettings) -> Bool {
    guard running, let config = configuration else { return false }
    let auto = s.focusMode == "auto"
    guard config.isAutoFocusEnabled != auto else { return false }
    config.isAutoFocusEnabled = auto
    session.run(config)
    applyCamera(s)
    return true
  }

  public func stop() {
    let used = configuration != nil
    session.pause()
    running = false
    configuration = nil
    guard used else { return }
    // A paused ARSession keeps hold of the cameras: the next AVCaptureDevice format change then
    // blocks for ~9 s (AR -> camera mode switch). Dropping the session releases them at once.
    session.delegate = nil
    let next = ARSession()
    next.delegate = self
    next.delegateQueue = delegateQueue
    session = next
    NotificationCenter.default.post(name: Self.sessionReplacedNotification, object: next)
  }


  // MARK: ARSessionDelegate (do not retain `frame`, §8.5)

  public func session(_ session: ARSession, didUpdate frame: ARFrame) {
    frameCount &+= 1
    lastFrameTime = frame.timestamp
    let cam = frame.camera
    var p = MnPoseSample()
    p.header.streamID = Self.poseStreamId
    p.header.seq = seq
    seq &+= 1
    p.header.deviceTimeNs = deviceTimeNs(fromSeconds: frame.timestamp)
    let t = cam.transform
    p.position.x = Double(t.columns.3.x)
    p.position.y = Double(t.columns.3.y)
    p.position.z = Double(t.columns.3.z)
    let q = simd_quatf(t)
    p.orientation.x = Double(q.imag.x)
    p.orientation.y = Double(q.imag.y)
    p.orientation.z = Double(q.imag.z)
    p.orientation.w = Double(q.real)
    switch cam.trackingState {
    case .normal: p.tracking = .normal
    case .limited: p.tracking = .limited
    case .notAvailable: p.tracking = .notAvailable
    }
    let k = cam.intrinsics
    p.intrinsics.width = UInt32(frame.camera.imageResolution.width)
    p.intrinsics.height = UInt32(frame.camera.imageResolution.height)
    p.intrinsics.fx = Double(k.columns.0.x)
    p.intrinsics.fy = Double(k.columns.1.y)
    p.intrinsics.cx = Double(k.columns.2.x)
    p.intrinsics.cy = Double(k.columns.2.y)
    onPose?(p)
    onImage?(frame.capturedImage, frame.timestamp, k)
    if depthEnabled, let d = depthSmoothed ? frame.smoothedSceneDepth : frame.sceneDepth {
      onDepth?(d.depthMap, d.confidenceMap, frame.timestamp, k, cam.imageResolution)
    }
  }

  public func session(_ session: ARSession, cameraDidChangeTrackingState camera: ARCamera) {
    trackingState = camera.trackingState
    onTracking?(camera.trackingState)
  }

  public func session(_ session: ARSession, didFailWithError error: Error) {
    NSLog("[imuninn] ar session failed: \(error)")
    running = false
    onError?("AR session failed: \(error.localizedDescription)")
  }

  public func sessionWasInterrupted(_ session: ARSession) {
    NSLog("[imuninn] ar session interrupted")
  }
}
