// Location source, stream "gps" (protocol v9). Port of ios/Core/LocationSource.swift on the
// platform LocationManager (no Google Play Services dependency): the fused provider on
// Android 12+, the GPS provider otherwise. About one fix per second. Off by default; the
// permission dialog appears the first time the stream is enabled.
//
// Timestamps: Location.elapsedRealtimeNanos is CLOCK_BOOTTIME, the same base as deviceTimeNs()
// and every other stream. Location.time (UTC) is sent as utc_time_ns.
package expo.modules.muninncore.core

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.location.LocationRequest
import android.location.altitude.AltitudeConverter
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import io.imuninn.proto.Header
import io.imuninn.proto.LocationSample
import java.util.concurrent.Executor

class LocationSource(private val ctx: Context) {
  companion object {
    const val STREAM_ID = "gps"
    val ACCURACIES = listOf("best", "100m")
    private const val TAG = "imuninn.gps"
    private const val INTERVAL_MS = 1000L

    fun available(ctx: Context): Boolean {
      val m = ctx.getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return false
      return try { m.allProviders.isNotEmpty() } catch (e: Exception) { false }
    }
  }

  private val manager = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
  private val thread = HandlerThread("imuninn.gps").apply { start() }
  private val handler = Handler(thread.looper)
  private var seq = 0L          // keeps counting across restarts
  @Volatile private var wantRunning = false
  private var mslConverter: Any? = null   // AltitudeConverter, API 34+

  @Volatile var running = false
    private set
  /** Called on the location thread with each fix. */
  var onSample: ((LocationSample) -> Unit)? = null
  /** Permission denied / provider off, for Status.lastError. */
  var onError: ((String) -> Unit)? = null
  /** Asks the user for a runtime permission (set by the Expo module, which owns the activity). */
  var requestPermission: ((String, (Boolean) -> Unit) -> Unit)? = null

  private val granted: Boolean
    get() = ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
      ctx.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

  private val listener = object : LocationListener {
    override fun onLocationChanged(location: Location) { publish(location) }
    override fun onProviderEnabled(provider: String) {}
    override fun onProviderDisabled(provider: String) { onError?.invoke("location is turned off on this phone") }
    @Deprecated("Deprecated in Java")
    override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
  }

  fun start(accuracy: String) {
    stop()
    wantRunning = true
    if (granted) { handler.post { register(accuracy) }; return }
    val ask = requestPermission
    if (ask == null) { onError?.invoke("location permission missing"); return }
    // The module asks for fine and coarse together (Android 12+ ignores a request for fine alone).
    ask(Manifest.permission.ACCESS_FINE_LOCATION) { ok ->
      if (!wantRunning) return@ask
      if (ok || granted) handler.post { register(accuracy) }
      else onError?.invoke("location permission denied (Settings > Apps > iMuninn > Permissions)")
    }
  }

  fun stop() {
    wantRunning = false
    if (running) try { manager.removeUpdates(listener) } catch (e: Exception) { Log.w(TAG, "removeUpdates: $e") }
    running = false
  }

  @SuppressLint("MissingPermission")
  private fun register(accuracy: String) {
    if (!wantRunning || running) return
    val provider = when {
      Build.VERSION.SDK_INT >= 31 && manager.allProviders.contains(LocationManager.FUSED_PROVIDER) -> LocationManager.FUSED_PROVIDER
      manager.allProviders.contains(LocationManager.GPS_PROVIDER) -> LocationManager.GPS_PROVIDER
      manager.allProviders.contains(LocationManager.NETWORK_PROVIDER) -> LocationManager.NETWORK_PROVIDER
      else -> { onError?.invoke("no location provider on this device"); return }
    }
    try {
      if (Build.VERSION.SDK_INT >= 31) {
        val quality = if (accuracy == "100m") LocationRequest.QUALITY_BALANCED_POWER_ACCURACY else LocationRequest.QUALITY_HIGH_ACCURACY
        val req = LocationRequest.Builder(INTERVAL_MS).setQuality(quality).setMinUpdateIntervalMillis(INTERVAL_MS / 2).build()
        manager.requestLocationUpdates(provider, req, Executor { r -> handler.post(r) }, listener)
      } else {
        manager.requestLocationUpdates(provider, INTERVAL_MS, 0f, listener, thread.looper)
      }
      running = true
      if (!manager.isProviderEnabled(provider)) onError?.invoke("location is turned off on this phone")
    } catch (e: Exception) {
      onError?.invoke("location: ${e.message}")
    }
  }

  private fun publish(l: Location) {
    if (!wantRunning) return
    val b = LocationSample.newBuilder()
    b.header = Header.newBuilder().setStreamId(STREAM_ID).setSeq(seq++).setDeviceTimeNs(l.elapsedRealtimeNanos).build()
    b.utcTimeNs = l.time * 1_000_000L
    b.latitudeDeg = l.latitude
    b.longitudeDeg = l.longitude
    b.horizontalAccuracyM = if (l.hasAccuracy()) l.accuracy.toDouble() else -1.0
    if (l.hasAltitude()) {
      b.ellipsoidalAltitudeM = l.altitude   // Android altitudes are above the WGS 84 ellipsoid
      mslAltitude(l)?.let { b.altitudeM = it }
    }
    if (Build.VERSION.SDK_INT >= 26 && l.hasVerticalAccuracy()) b.verticalAccuracyM = l.verticalAccuracyMeters.toDouble()
    if (l.hasSpeed()) {
      b.speedMps = l.speed.toDouble()
      if (Build.VERSION.SDK_INT >= 26 && l.hasSpeedAccuracy()) b.speedAccuracyMps = l.speedAccuracyMetersPerSecond.toDouble()
    }
    if (l.hasBearing()) {
      b.courseDeg = l.bearing.toDouble()
      if (Build.VERSION.SDK_INT >= 26 && l.hasBearingAccuracy()) b.courseAccuracyDeg = l.bearingAccuracyDegrees.toDouble()
    }
    onSample?.invoke(b.build())
  }

  /** Height above mean sea level: Android 14+ only (from the fix, or converted with the system geoid model). */
  private fun mslAltitude(l: Location): Double? {
    if (Build.VERSION.SDK_INT < 34) return null
    if (l.hasMslAltitude()) return l.mslAltitudeMeters
    return try {
      val conv = (mslConverter as? AltitudeConverter) ?: AltitudeConverter().also { mslConverter = it }
      conv.addMslAltitudeToLocation(ctx, l)   // reads the geoid file; we are on the location thread
      if (l.hasMslAltitude()) l.mslAltitudeMeters else null
    } catch (e: Exception) {
      null
    }
  }
}
