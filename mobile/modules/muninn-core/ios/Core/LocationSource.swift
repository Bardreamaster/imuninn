// Location source, stream "gps" (protocol v9). Core Location: GNSS fused with Wi-Fi / cell,
// about one fix per second. Off by default; the permission prompt ("While Using the App")
// appears the first time the stream is enabled.
//
// Timestamps: CLLocation.timestamp is wall-clock time. It is moved onto the device clock
// (CACurrentMediaTime, shared with every other stream) by subtracting the fix's age; the
// wall-clock value is sent as utc_time_ns.
import CoreLocation
import Foundation
import QuartzCore

public final class LocationSource: NSObject, CLLocationManagerDelegate {
  public static let streamId = "gps"
  public static let accuracies = ["best", "navigation", "10m", "100m"]

  // CLLocationManager wants a thread with a run loop: everything here runs on the main queue.
  private var manager: CLLocationManager?
  private var seq: UInt64 = 0
  private var wantRunning = false
  private var accuracy = "best"

  public private(set) var running = false
  /// Called on the main queue with each fix.
  public var onSample: ((MnLocationSample) -> Void)?
  /// Permission denied / location services off, for Status.lastError.
  public var onError: ((String) -> Void)?

  public override init() { super.init() }

  public func start(accuracy: String) {
    DispatchQueue.main.async {
      self.wantRunning = true
      self.accuracy = accuracy
      let m = self.manager ?? CLLocationManager()
      if self.manager == nil {
        m.delegate = self
        self.manager = m
      }
      m.desiredAccuracy = Self.clAccuracy(accuracy)
      m.distanceFilter = kCLDistanceFilterNone
      m.activityType = .other
      m.pausesLocationUpdatesAutomatically = false
      self.startIfAuthorized(m)
    }
  }

  public func stop() {
    DispatchQueue.main.async {
      self.wantRunning = false
      self.manager?.stopUpdatingLocation()
      self.running = false
    }
  }

  private static func clAccuracy(_ s: String) -> CLLocationAccuracy {
    switch s {
    case "navigation": return kCLLocationAccuracyBestForNavigation
    case "10m": return kCLLocationAccuracyNearestTenMeters
    case "100m": return kCLLocationAccuracyHundredMeters
    default: return kCLLocationAccuracyBest
    }
  }

  private func startIfAuthorized(_ m: CLLocationManager) {
    guard wantRunning else { return }
    switch m.authorizationStatus {
    case .authorizedWhenInUse, .authorizedAlways:
      m.startUpdatingLocation()
      running = true
    case .notDetermined:
      m.requestWhenInUseAuthorization()   // answer arrives in locationManagerDidChangeAuthorization
    case .denied, .restricted:
      onError?("location permission denied (Settings > iMuninn > Location)")
    @unknown default:
      break
    }
  }

  // MARK: CLLocationManagerDelegate (main queue)

  public func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
    if wantRunning, !running { startIfAuthorized(manager) }
  }

  public func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
    guard wantRunning else { return }
    for loc in locations where loc.horizontalAccuracy >= 0 {
      var s = MnLocationSample()
      s.header.streamID = Self.streamId
      s.header.seq = seq
      seq &+= 1
      let age = max(0, Date().timeIntervalSince(loc.timestamp))
      s.header.deviceTimeNs = deviceTimeNs(fromSeconds: max(0, CACurrentMediaTime() - age))
      s.utcTimeNs = UInt64((max(0, loc.timestamp.timeIntervalSince1970) * 1_000_000_000).rounded())
      s.latitudeDeg = loc.coordinate.latitude
      s.longitudeDeg = loc.coordinate.longitude
      s.horizontalAccuracyM = loc.horizontalAccuracy
      if loc.verticalAccuracy > 0 {
        s.altitudeM = loc.altitude
        s.ellipsoidalAltitudeM = loc.ellipsoidalAltitude
        s.verticalAccuracyM = loc.verticalAccuracy
      }
      if loc.speed >= 0 {
        s.speedMps = loc.speed
        if loc.speedAccuracy >= 0 { s.speedAccuracyMps = loc.speedAccuracy }
      }
      if loc.course >= 0 {
        s.courseDeg = loc.course
        if loc.courseAccuracy >= 0 { s.courseAccuracyDeg = loc.courseAccuracy }
      }
      onSample?(s)
    }
  }

  public func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
    // kCLErrorLocationUnknown is transient (no fix yet): Core Location keeps trying.
    if let e = error as? CLError, e.code == .locationUnknown { return }
    if let e = error as? CLError, e.code == .denied {
      onError?("location permission denied (Settings > iMuninn > Location)")
      return
    }
    onError?("location: \(error.localizedDescription)")
  }
}
