# GPS and barometer

From protocol v9 the phone can send its location and barometer as two streams: `gps` (`LocationSample`) and `baro` (`BarometerSample`). Both iOS and Android support them. They are off by default and independent of each other; switching them does not interrupt the camera.

```python
import imuninn

with imuninn.connect("10.0.0.5") as dev:
    dev.set("gps.enabled", True)       # the phone asks for location permission the first time
    dev.set("baro.enabled", True)      # iOS asks for Motion & Fitness permission the first time
    dev.start()
    for stream, s in dev.iter():
        if stream == "gps":
            alt = f"{s.altitude_m:.1f} m" if s.HasField("altitude_m") else "unknown"
            print(f"{s.latitude_deg:.7f}, {s.longitude_deg:.7f} ±{s.horizontal_accuracy_m:.1f} m altitude {alt}")
        elif stream == "baro":
            print(f"{s.pressure_pa / 100:.2f} hPa, relative altitude {s.relative_altitude_m:+.2f} m")
```

## GPS (stream `gps`)

The data comes from the system's location service: Core Location on iOS (satellites fused with Wi-Fi and cell towers), the system's fused provider (Android 12 and later) or the GPS provider on Android. The app asks for one fix per second; how often fixes actually come depends on the signal: indoors an iPhone 17 Pro delivered one every 5–6 s (at most 12 s apart, accuracy 7–11 m, vertical accuracy 30 m) and a Pixel 10a one about every 7 s. Coordinates are WGS 84.

| field | unit | notes |
| --- | --- | --- |
| `latitude_deg` / `longitude_deg` | degrees | north and east positive |
| `horizontal_accuracy_m` | metres | radius of uncertainty (about 68 %); indoors the fix may come from Wi-Fi only and reach tens of metres |
| `altitude_m` | metres | height above mean sea level. Optional |
| `ellipsoidal_altitude_m` | metres | height above the WGS 84 ellipsoid. Optional |
| `vertical_accuracy_m` | metres | altitude uncertainty. Optional |
| `speed_mps` / `speed_accuracy_mps` | m/s | ground speed and its uncertainty. Optional |
| `course_deg` / `course_accuracy_deg` | degrees | direction of travel, clockwise from true north. Optional; usually absent when standing still |
| `utc_time_ns` | nanoseconds | UTC time of the fix (Unix epoch) |

Fields marked optional are absent when the phone does not know them: test with `s.HasField("speed_mps")` rather than treating 0 as "missing".

| parameter | values | default | notes |
| --- | --- | --- | --- |
| `gps.enabled` | bool | `false` | on / off |
| `gps.accuracy` | iOS: `best` / `navigation` / `10m` / `100m`; Android: `best` / `100m` | `best` | desired accuracy. `navigation` is the most accurate and uses the most power; `100m` saves power |

Platform differences:

- **Altitude**: iOS reports both heights. An Android fix only has the ellipsoidal height; on Android 14 and later the system's geoid model converts it to mean sea level, older versions send `ellipsoidal_altitude_m` only.
- **Permission**: "While Using the App" on iOS. Android asks for precise and approximate location together; approximate alone works, with kilometre-level accuracy.
- The app captures only in the foreground, and that includes location.

## Barometer (stream `baro`)

| field | unit | notes |
| --- | --- | --- |
| `pressure_pa` | pascals | absolute air pressure (1 hPa = 100 Pa) |
| `relative_altitude_m` | metres | height change since the stream started, up is positive |

| parameter | values | default | notes |
| --- | --- | --- | --- |
| `baro.enabled` | bool | `false` | on / off |
| `baro.rate_hz` | 1–25 (Android only) | 1 | iOS is fixed at about 1 Hz and has no such parameter |

On iOS the relative altitude comes from the system (`CMAltimeter`). Measured on an iPhone 17 Pro: about 0.95 Hz; lifting or lowering the phone by about 0.9 m takes 4–5 s to show fully in the relative altitude (the system smooths it), and each reading arrives 1.6–2.7 s after its timestamp, so align by `device_time_ns`, not by arrival time. Android has no such API, so it is derived from the pressure with the standard atmosphere and drifts slowly with the weather; on a Pixel 10a at rest it wandered within ±0.15 m. A phone without a barometer does not list the stream.

## Time and synchronisation

`header.device_time_ns` of both streams is on the same device clock as video, IMU and pose, so they align by timestamp directly. iOS reports fix times on the wall clock; the app moves them onto the device clock using the age of the fix. `utc_time_ns` keeps the UTC time the system reported, which follows the phone's own clock: on a Pixel 10a whose clock ran 1.2 s fast it was 1.2 s ahead of an NTP-synced PC, while `device_time_ns` stayed in step with the IMU (the fix arrives 40–150 ms after its timestamp). Use `device_time_ns` to align with the other streams.

## Transport, recording and viewing

- Sent over UDP like the IMU (WebSocket for browsers); samples may be dropped.
- Phone-side recordings, `imuninn record` and the browser recorder all include them: MCAP topics `/gps` (`LocationSample`) and `/baro` (`BarometerSample`).

```bash
imuninn record --start --gps --baro -o run1.mcap
imuninn watch --start --stream gps --every 1
```

- `imuninn rerun` plots altitude, speed, accuracy, pressure and relative altitude, and puts each fix on a map view (map tiles need an internet connection).
- The browser viewer shows the latest readings in its "GPS and barometer" card and loads no map.
- C++: `client.on_location(...)`, `client.on_barometer(...)`.
