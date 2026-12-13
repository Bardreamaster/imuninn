// Barometer source, stream "baro" (protocol v9). CMAltimeter: absolute pressure and the height
// change since the updates started, about once per second. Off by default: iOS asks for the
// Motion & Fitness permission the first time it starts.
//
// Timestamps: CMAltitudeData.timestamp is seconds since boot, the same base as the IMU and
// ARKit, so no conversion is needed.
import CoreMotion
import Foundation

public final class BarometerSource {
  public static let streamId = "baro"

  private let altimeter = CMAltimeter()
  private let queue: OperationQueue = {
    let q = OperationQueue()
    q.name = "imuninn.baro"
    q.maxConcurrentOperationCount = 1
    return q
  }()
  private var seq: UInt64 = 0

  public private(set) var running = false
  /// Called on the barometer queue with each reading.
  public var onSample: ((MnBarometerSample) -> Void)?
  /// Permission denied / sensor failure, for Status.lastError.
  public var onError: ((String) -> Void)?

  public init() {}

  public static var available: Bool { CMAltimeter.isRelativeAltitudeAvailable() }

  public func start() {
    stop()
    guard Self.available else { return }
    let status = CMAltimeter.authorizationStatus()
    if status == .denied || status == .restricted {
      onError?("motion permission denied (Settings > iMuninn > Motion & Fitness)")
      return
    }
    running = true
    altimeter.startRelativeAltitudeUpdates(to: queue) { [weak self] data, err in
      guard let self else { return }
      guard let data else {
        if let err { self.onError?("barometer: \(err.localizedDescription)") }
        return
      }
      var s = MnBarometerSample()
      s.header.streamID = Self.streamId
      s.header.seq = self.seq
      self.seq &+= 1
      s.header.deviceTimeNs = deviceTimeNs(fromSeconds: data.timestamp)
      s.pressurePa = data.pressure.doubleValue * 1000   // CMAltimeter reports kilopascals
      s.relativeAltitudeM = data.relativeAltitude.doubleValue
      self.onSample?(s)
    }
  }

  public func stop() {
    if running { altimeter.stopRelativeAltitudeUpdates() }
    running = false
  }
}
