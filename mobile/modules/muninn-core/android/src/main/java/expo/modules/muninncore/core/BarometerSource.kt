// Barometer source, stream "baro" (protocol v9). Sensor.TYPE_PRESSURE (hPa), no permission
// needed. Port of ios/Core/BarometerSource.swift; Android has no relative-altitude API, so the
// height change since the stream started comes from the pressure with the standard atmosphere
// (SensorManager.getAltitude).
//
// Timestamps are SensorEvent.timestamp (CLOCK_BOOTTIME ns), the same base as deviceTimeNs().
package expo.modules.muninncore.core

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import io.imuninn.proto.BarometerSample
import io.imuninn.proto.Header

class BarometerSource(ctx: Context) {
  companion object {
    const val STREAM_ID = "baro"

    fun available(ctx: Context): Boolean =
      (ctx.getSystemService(Context.SENSOR_SERVICE) as SensorManager).getDefaultSensor(Sensor.TYPE_PRESSURE) != null
  }

  private val manager = ctx.getSystemService(Context.SENSOR_SERVICE) as SensorManager
  private val thread = HandlerThread("imuninn.baro").apply { start() }
  private val handler = Handler(thread.looper)
  private var seq = 0L          // keeps counting across restarts
  private var startAltitude = Float.NaN
  // The sampling period passed to registerListener is only a hint: the Pixel 10a delivers
  // about 12.5 Hz when asked for 1 Hz. Readings are thinned to one per period on average
  // (a due time that advances by the period, so 12.5 Hz in still gives 10 Hz out).
  @Volatile private var periodNs = 1_000_000_000L
  private var nextDueNs = Long.MIN_VALUE

  @Volatile var running = false
    private set
  /** Called on the barometer thread with each reading. */
  var onSample: ((BarometerSample) -> Unit)? = null

  private val listener = object : SensorEventListener {
    override fun onSensorChanged(e: SensorEvent) {
      val t = e.timestamp
      if (nextDueNs != Long.MIN_VALUE && t < nextDueNs) return
      // Fell behind by more than a period (first reading, or a gap): restart the schedule here.
      nextDueNs = if (nextDueNs == Long.MIN_VALUE || t - nextDueNs >= periodNs) t + periodNs else nextDueNs + periodNs
      val hPa = e.values[0]
      val altitude = SensorManager.getAltitude(SensorManager.PRESSURE_STANDARD_ATMOSPHERE, hPa)
      if (startAltitude.isNaN()) startAltitude = altitude
      val b = BarometerSample.newBuilder()
      b.header = Header.newBuilder().setStreamId(STREAM_ID).setSeq(seq++).setDeviceTimeNs(e.timestamp).build()
      b.pressurePa = hPa.toDouble() * 100.0
      b.relativeAltitudeM = (altitude - startAltitude).toDouble()
      onSample?.invoke(b.build())
    }
    override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) {}
  }

  fun start(rateHz: Int) {
    stop()
    val sensor = manager.getDefaultSensor(Sensor.TYPE_PRESSURE) ?: return
    startAltitude = Float.NaN
    val hz = rateHz.coerceIn(1, 50)
    periodNs = 1_000_000_000L / hz
    nextDueNs = Long.MIN_VALUE
    running = true
    manager.registerListener(listener, sensor, 1_000_000 / hz, handler)
  }

  fun stop() {
    if (running) manager.unregisterListener(listener)
    running = false
  }
}
