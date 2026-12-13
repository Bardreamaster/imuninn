import "../../../docs/design/tokens.css";
import { decodeDepth, depthRangeMm, depthToImage } from "./depth";
import { LiveSource, type Welcome } from "./live";
import { LeaseError, patchFor, PhoneSource, STATUS, valueOf, type ConfigResult, type DeviceConfig, type PhoneWelcome, type Scalar, type SessionState } from "./phone";
import type { CameraState } from "./proto";
import { ParamPanel } from "./params";
import { BUILTIN, dumpProfile, fromConfig, parseProfile, toPatch } from "./profiles";
import { McapRecorder } from "./recorder";
import { McapSource } from "./mcap";
import { RollingPlot } from "./plots";
import { Pose3D } from "./pose3d";
import { OrientationTracker, type OrientMode } from "./orientation";
import { applyLang, currentLang, t } from "./i18n";
import { BATTERY, THERMAL, TRACKING, type BarometerSample, type Body, type Header, type LocationSample } from "./proto";
import { H264Canvas, webCodecsAvailable } from "./video";
import { AudioPlayer, chunkSamples, levelDbfs } from "./audio";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// ---------------------------------------------------------------- panels
const video = new H264Canvas($("video"));
const depthCanvas = $<HTMLCanvasElement>("depth");
const depthCtx = depthCanvas.getContext("2d")!;
const traj = new Pose3D($("pose"));
const orient = new OrientationTracker();
const accelPlot = new RollingPlot($("accel"), 3, 600, ["#ef5350", "#66bb6a", "#42a5f5"], "accel", "m/s²");
const gyroPlot = new RollingPlot($("gyro"), 3, 600, ["#ef5350", "#66bb6a", "#42a5f5"], "gyro", "rad/s");
const levelPlot = new RollingPlot($("audio-level"), 1, 300, ["#ffb74d"], "level", "dBFS");
const player = new AudioPlayer();
let audioInfo = "";
const logEl = $("log");
const statusEl = $("status");

function log(s: string): void {
  const t = new Date().toLocaleTimeString();
  logEl.textContent = `${t} ${s}\n` + (logEl.textContent ?? "").split("\n").slice(0, 200).join("\n");
}
type Tone = "ok" | "warn" | "err" | "muted";
function setStatus(s: string, tone: Tone = "muted"): void {
  statusEl.textContent = s;
  $("status-dot").className = `dot ${tone}`;
}
/** Map a transport status line to the pill: connected → ok, closing / errors → err, else muted. */
function statusFromSource(s: string): void {
  if (s === "connected") setStatus(t("st_connected"), "ok");
  else if (s.startsWith("connecting")) setStatus(t("st_connecting"), "warn");
  else if (s.startsWith("closed") || s.includes("error") || s.includes("failed")) setStatus(t("st_error"), "err");
}
video.onError = (e) => log(`video decode error: ${e}`);
applyLang();
$("lang").onclick = () => {
  applyLang(currentLang() === "zh" ? "en" : "zh"); onLiveClosedLabels(); renderedRunning = null;
  $("btn-listen").textContent = player.enabled ? t("audio_mute") : t("audio_listen");
  panel.render(); renderLease(); renderDeviceInfo(); renderRecButtons(); renderClock();
};
if (!webCodecsAvailable()) log(t("no_webcodecs"));
if (location.protocol === "https:") $("https-hint").hidden = false;
const orientSel = $<HTMLSelectElement>("orient");
orientSel.value = (localStorage.getItem("imuninn.orient") as OrientMode) || "auto";
orient.mode = orientSel.value as OrientMode;
orientSel.onchange = () => { orient.mode = orientSel.value as OrientMode; localStorage.setItem("imuninn.orient", orient.mode); };
let sessionMode = "ar";

// ---------------------------------------------------------------- stream stats
class StreamStat {
  n = 0; drops = 0; lastSeq = -1; private win: number[] = [];
  observe(h: Header): void {
    this.n++;
    if (this.lastSeq >= 0 && h.seq > this.lastSeq + 1) this.drops += h.seq - this.lastSeq - 1;
    this.lastSeq = h.seq;
    this.win.push(performance.now());
  }
  /** Rate over the last 2 s, evaluated now (so a stopped stream decays to 0). */
  get hz(): number {
    const now = performance.now();
    while (this.win.length && this.win[0] < now - 2000) this.win.shift();
    return this.win.length / 2;
  }
  reset(): void { this.n = 0; this.drops = 0; this.lastSeq = -1; this.win = []; }
}
const stats: Record<string, StreamStat> = {};
function stat(id: string): StreamStat { return (stats[id] ??= new StreamStat()); }
let lastTracking = -1;
let lastHealth: { video_kbps: number } | null = null;
function renderStats(): void {
  for (const [id, s] of Object.entries(stats)) {
    const el = document.getElementById(`stat-${id}`);
    if (!el) continue;
    const unit = id === "rgb" ? "fps" : "Hz";
    el.textContent = `${s.hz.toFixed(1)} ${unit} · ${s.n.toLocaleString()}${s.drops ? ` · ${t("dropped")} ${s.drops}` : ""}` +
      (id === "rgb" && video.latencyMs ? ` · +${video.latencyMs.toFixed(0)} ms` : "") +
      (id === "rgb" && video.width ? ` · ${video.width}×${video.height}` : "");
  }
  const hz = (id: string) => (stats[id]?.hz ?? 0).toFixed(1);
  $("st-pose").textContent = hz("ar_pose");
  $("st-imu").textContent = hz("imu");
  $("st-video").textContent = hz("rgb");
  $("st-video-unit").textContent = lastHealth ? ` fps · ${(lastHealth.video_kbps / 1000).toFixed(1)} Mbps` : " fps";
  $("st-depth").textContent = hz("depth");
  $("st-audio").textContent = hz("audio");
  const drops = Object.values(stats).reduce((a, s) => a + s.drops, 0);
  const d = $("st-drops"); d.textContent = String(drops); d.className = `stat-value${drops ? " warn" : ""}`;
  const tr = $("st-tracking");
  const name = TRACKING[lastTracking] ?? "—";
  tr.textContent = sessionMode === "camera" ? "—" : name;
  tr.className = `stat-value ${lastTracking === 3 ? "ok" : lastTracking === 2 ? "warn" : "muted"}`;
}

// ---------------------------------------------------------------- sample dispatch
let lastPoseText = "";
let healthText = "";
let liveFrontDepth = false;
let liveLens = "wide";
let lastLocation: LocationSample | null = null;
let lastBaro: BarometerSample | null = null;
let locationShown = "";
let depthPending: ImageData | null = null;

function handle(b: Body): void {
  switch (b.kind) {
    case "video":
      stat(b.msg.header.stream_id).observe(b.msg.header);
      video.push(b.msg);
      break;
    case "depth": {
      stat(b.msg.header.stream_id).observe(b.msg.header);
      try {
        const { depth, conf } = decodeDepth(b.msg);
        const range = depthRangeMm(depth);
        depthPending = depthToImage(depth, conf, b.msg.width, b.msg.height, range);
        $("depth-max").textContent = `${(range / 1000).toFixed(1)} m`;
        (depthPending as any)._rot = b.msg.rotation_deg;
      } catch (e) { log(`depth decode error: ${e}`); }
      break;
    }
    case "pose": {
      const m = b.msg;
      stat(m.header.stream_id).observe(m.header);
      traj.push(m.position, m.orientation);
      orient.fromPose(m.orientation);
      lastTracking = m.tracking;
      const p = m.position, q = m.orientation, k = m.intrinsics;
      lastPoseText = `t=${(m.header.device_time_ns / 1e9).toFixed(3)}s  seq=${m.header.seq}  tracking=${TRACKING[m.tracking] ?? m.tracking}\n` +
        `p=(${p.x.toFixed(3)}, ${p.y.toFixed(3)}, ${p.z.toFixed(3)}) m   q=(${q.x.toFixed(3)}, ${q.y.toFixed(3)}, ${q.z.toFixed(3)}, ${q.w.toFixed(3)})\n` +
        (k?.width ? `intrinsics ${k.width}×${k.height} fx=${k.fx.toFixed(1)} fy=${k.fy.toFixed(1)} cx=${k.cx.toFixed(1)} cy=${k.cy.toFixed(1)}` : "");
      break;
    }
    case "imu": {
      const m = b.msg;
      stat(m.header.stream_id).observe(m.header);
      accelPlot.push([m.accel.x, m.accel.y, m.accel.z]);
      gyroPlot.push([m.gyro.x, m.gyro.y, m.gyro.z]);
      if (sessionMode === "camera" || !stats["ar_pose"] || stats["ar_pose"].hz === 0) orient.fromAccel(m.accel.x, m.accel.y, m.accel.z);
      break;
    }
    case "audio": {
      const m = b.msg;
      stat(m.header.stream_id).observe(m.header);
      const x = chunkSamples(m);
      const db = levelDbfs(x);
      levelPlot.push([db]);
      player.push(m, x);
      const enc = m.encoding === 2 ? "f32" : m.encoding === 1 ? "s16" : `enc ${m.encoding}`;
      audioInfo = `${m.sample_rate} Hz · ${m.channels} ch · ${enc} · ${(m.frame_count / (m.sample_rate || 1) * 1000).toFixed(0)} ms · ` +
        `${t("audio_level")} ${db.toFixed(1)} dBFS${player.underruns ? ` · ${t("audio_underruns")} ${player.underruns}` : ""}`;
      break;
    }
    case "location":
      stat(b.msg.header.stream_id).observe(b.msg.header);
      lastLocation = b.msg;
      break;
    case "barometer":
      stat(b.msg.header.stream_id).observe(b.msg.header);
      lastBaro = b.msg;
      break;
    case "health": {
      const m = b.msg;
      stat(m.header.stream_id).observe(m.header);
      const th = THERMAL[m.thermal] ?? "?";
      lastHealth = m;
      const row = (k: string, v: string) => `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`;
      healthText = row(t("thermal"), `<span class="badge ${th}">${th}</span>${m.low_power_mode ? ` · ${t("low_power")}` : ""}`) +
        row(t("battery"), `${m.battery_level >= 0 ? (m.battery_level * 100).toFixed(0) + "%" : "?"} ${BATTERY[m.battery_state] ?? ""}`) +
        row(t("phone_rates"), `pose ${m.pose_hz.toFixed(0)} Hz · imu ${m.imu_hz.toFixed(0)} Hz · video ${m.video_fps.toFixed(0)} fps · depth ${m.depth_hz.toFixed(0)} Hz · audio ${(m.audio_hz ?? 0).toFixed(0)} Hz`) +
        row(t("video_rate"), `${(m.video_kbps / 1000).toFixed(2)} Mbit/s · encoder dropped ${m.encoder_dropped}`) +
        row(t("uptime"), `${(m.uptime_s / 60).toFixed(1)} min`);
      renderCameraState(m.camera);
      break;
    }
    case "gap":
      log(`gap on ${b.msg.header.stream_id}: ${b.msg.reason}`);
      video.reset();
      player.reset();
      break;
    case "config_changed":
      log("config changed");
      applyModeFromConfig((b.msg as any)?.config);
      break;
  }
}

// ---------------------------------------------------------------- render loop (decoupled from sample rate)
function frame(): void {
  video.extraRotation = orient.extra();
  video.present();
  if (depthPending) {
    const img = depthPending; depthPending = null;
    const rot = (((img as any)._rot as number) + orient.extra()) % 360;
    const w = img.width, h = img.height;
    const swap = rot === 90 || rot === 270;
    const cw = swap ? h : w, ch = swap ? w : h;
    if (depthCanvas.width !== cw || depthCanvas.height !== ch) { depthCanvas.width = cw; depthCanvas.height = ch; }
    if (!rot) depthCtx.putImageData(img, 0, 0);
    else {
      const tmp = new OffscreenCanvas(w, h);
      tmp.getContext("2d")!.putImageData(img, 0, 0);
      depthCtx.save(); depthCtx.translate(cw / 2, ch / 2); depthCtx.rotate((rot * Math.PI) / 180);
      depthCtx.drawImage(tmp, -w / 2, -h / 2); depthCtx.restore();
    }
  }
  traj.draw(); accelPlot.draw(); gyroPlot.draw(); levelPlot.draw();
  $("audio-info").textContent = audioInfo;
  $("pose-text").textContent = lastPoseText;
  $("health").innerHTML = healthText;
  renderLocation();
  renderStats();
  renderCaptureButton();
  renderRecInfo();
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

/** GPS / barometer readout (v9). Numbers only: no map tiles, the page works offline. */
function renderLocation(): void {
  const row = (k: string, v: string) => `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`;
  let html = "";
  const l = lastLocation;
  if (l) {
    const pm = (v?: number) => (v != null && v >= 0 ? ` ± ${v.toFixed(1)}` : "");
    const lat = l.latitude_deg.toFixed(7), lon = l.longitude_deg.toFixed(7);
    html += row(t("loc_position"), `${lat}, ${lon} · <a href="https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=18/${lat}/${lon}" target="_blank" rel="noopener">${t("loc_map")}</a>`);
    html += row(t("loc_accuracy"), l.horizontal_accuracy_m >= 0 ? `${l.horizontal_accuracy_m.toFixed(1)} m` : "—");
    html += row(t("loc_altitude"), l.altitude_m != null ? `${l.altitude_m.toFixed(1)}${pm(l.vertical_accuracy_m)} m` :
      l.ellipsoidal_altitude_m != null ? `${l.ellipsoidal_altitude_m.toFixed(1)}${pm(l.vertical_accuracy_m)} m (WGS 84)` : "—");
    html += row(t("loc_speed"), l.speed_mps != null ? `${l.speed_mps.toFixed(2)}${pm(l.speed_accuracy_mps)} m/s` : "—");
    html += row(t("loc_course"), l.course_deg != null ? `${l.course_deg.toFixed(0)}°` : "—");
    if (l.utc_time_ns) html += row(t("loc_time"), new Date(l.utc_time_ns / 1e6).toISOString().replace("T", " ").slice(0, 19) + " UTC");
  }
  if (lastBaro) {
    html += row(t("baro_pressure"), `${(lastBaro.pressure_pa / 100).toFixed(2)} hPa`);
    html += row(t("baro_rel_alt"), `${lastBaro.relative_altitude_m >= 0 ? "+" : ""}${lastBaro.relative_altitude_m.toFixed(2)} m`);
  }
  if (html === locationShown) return;   // a link lives in here: do not rebuild it on every frame
  locationShown = html;
  $("location").innerHTML = html;
  $("location-empty").style.display = html ? "none" : "";
}

function resetViews(): void {
  lastLocation = null; lastBaro = null;
  for (const s of Object.values(stats)) s.reset();
  traj.clear(); video.reset(); player.reset(); lastPoseText = ""; healthText = ""; depthPending = null; audioInfo = "";
  depthCtx.clearRect(0, 0, depthCanvas.width, depthCanvas.height);
}

// ---------------------------------------------------------------- live sources
// Two ways in: straight to the phone (protocol v5, "host[:port]") or through the
// `imuninn web` relay ("ws://host:7430/ws", also used for MCAP replay without a phone).
const live = new LiveSource();
const phone = new PhoneSource();
// The phone names the lease holder by client name: make ours distinguishable from another tab's.
phone.clientName = `web-viewer-${Math.random().toString(36).slice(2, 6)}`;
const panel = new ParamPanel($("params"));
const wsUrl = $<HTMLInputElement>("ws-url");
// A ws:// URL still selects the relay-style JSON source (kept for replay tooling), but the
// default and all user-facing text are the phone's address.
wsUrl.value = localStorage.getItem("imuninn.ws") || "";
const isRelayUrl = (v: string) => /^wss?:\/\//.test(v);
const activeOpen = () => live.open || phone.open;
let liveHasLidar = false;
function onLiveClosedLabels(): void { $("btn-connect").textContent = activeOpen() ? t("disconnect") : t("connect"); }
function onLiveClosed(): void {
  $("device-name").textContent = t("subtitle_idle");
  if (!mcap) setStatus(t("st_disconnected"), "muted");
  $<HTMLButtonElement>("btn-start").disabled = true; $<HTMLButtonElement>("btn-stop").disabled = true;
  $<HTMLInputElement>("depth-enable").disabled = true; $<HTMLSelectElement>("mode").disabled = true;
  $<HTMLInputElement>("audio-enable").disabled = true;
  $("btn-connect").textContent = t("connect");
  setPhoneControls(false);
  panel.clear(); $("params-empty").hidden = false;
  phoneRecording = false; renderRecButtons(); renderLease(); renderClock(); renderDeviceInfo();
  renderSession(null); renderCameraState(null); renderAdvancedAvailability(); lastSessionError = "";
  if (recorder) void stopMcapRecording();
}
function onLiveReady(name: string, streams: string[], subscribed: Set<string>, isLive: boolean, hasLidar: boolean, depthOn: boolean,
                     subscribe: (id: string, on: boolean) => void, audioOn: boolean | null = null): void {
  $("device-name").textContent = name;
  liveHasLidar = hasLidar;
  $<HTMLButtonElement>("btn-start").disabled = !isLive; $<HTMLButtonElement>("btn-stop").disabled = !isLive;
  $<HTMLSelectElement>("mode").disabled = !isLive;
  $<HTMLInputElement>("depth-enable").checked = depthOn;
  updateDepthToggle(isLive);
  // Only the direct phone connection can switch the microphone (null = phone has no audio stream / relay).
  const audioEl = $<HTMLInputElement>("audio-enable");
  audioEl.disabled = !isLive || audioOn === null;
  audioEl.checked = !!audioOn;
  $("audio-label").style.opacity = audioEl.disabled ? ".5" : "1";
  $("btn-connect").textContent = t("disconnect");
  renderStreamToggles(streams, subscribed, subscribe);
}
/** Depth: AR mode on LiDAR phones, or camera mode with the front lens on an iPhone (TrueDepth, v9). */
function updateDepthToggle(isLive = activeOpen()): void {
  const ok = isLive && (sessionMode === "ar" ? liveHasLidar : liveFrontDepth && liveLens === "front");
  $<HTMLInputElement>("depth-enable").disabled = !ok;
  $("depth-label").title = sessionMode === "camera" ? t("depth_ar_only") : "";
  $("depth-label").style.opacity = ok ? "1" : ".5";
}
function applyModeFromConfig(cfg: any): void {
  if (!cfg) return;
  const m = cfg.mode === 2 || cfg.mode === "SESSION_MODE_CAMERA" ? "camera" : "ar";
  sessionMode = m;
  $<HTMLSelectElement>("mode").value = m;
  liveLens = (cfg.streams ?? []).find((s: any) => s.stream_id === "rgb")?.params?.lens?.s ?? "wide";
  // The quick switches follow the phone too (another client or the phone's own UI may flip them).
  const enabled = (id: string) => !!(cfg.streams ?? []).find((s: any) => s.stream_id === id && s.enabled);
  if (phone.open) {
    $<HTMLInputElement>("depth-enable").checked = enabled("depth");
    $<HTMLInputElement>("audio-enable").checked = enabled("audio");
  }
  updateDepthToggle();
}

// ---------------------------------------------------------------- phone control (parity with the Python client)
/** One partial config to the phone, with the outcome in the log. Returns null when nothing was applied. */
async function applyPatch(patch: DeviceConfig, what: string, retry = true): Promise<ConfigResult | null> {
  try {
    const r = await phone.setConfig(patch);
    const stale = r.fields.find((f) => f.key === "config_version" && f.status === 3);
    if (stale && retry) {
      // Someone else changed the config since we last heard: take the new version and try once more.
      await phone.fetchConfig();
      log(t("stale_retry"));
      return applyPatch(patch, what, false);
    }
    for (const f of r.fields) {
      const eff = valueOf(f.effective);
      log(`${f.key} ${STATUS[f.status] ?? f.status}${eff !== undefined ? ` = ${eff}` : ""}${f.reason ? ` (${f.reason})` : ""}`);
    }
    if (r.session_restarted) log(t("session_restarted"));
    return r;
  } catch (err) {
    log(err instanceof LeaseError ? `${t("lease_blocked")}: ${err.message}` : `set ${what} failed: ${err instanceof Error ? err.message : err}`);
    return null;
  }
}
async function setParam(key: string, value: Scalar): Promise<ConfigResult | null> {
  const patch = patchFor(key, value, phone.spec(key)?.kind);
  return applyPatch(patch, key);
}
panel.onSet = setParam;

function setPhoneControls(on: boolean): void {
  for (const id of ["btn-phone-rec", "btn-mcap-rec", "btn-sync", "btn-lease", "btn-refresh", "btn-profile-apply", "btn-profile-save", "profile", "profile-file"])
    $<HTMLButtonElement>(id).disabled = !on;
}

// lease
function renderLease(): void {
  const mine = !!phone.leaseHolder && phone.leaseHolder === phone.clientName;
  $("lease-pill").hidden = !phone.open;
  $("lease-text").textContent = !phone.leaseHolder ? t("lease_free") : mine ? t("lease_mine") : `${t("lease_other")} ${phone.leaseHolder}`;
  $("lease-dot").className = `dot ${!phone.leaseHolder ? "muted" : mine ? "ok" : "warn"}`;
  $("btn-lease").textContent = mine ? t("lease_release") : t("lease_take");
}
phone.onLease = (holder, event) => {
  log(`lease ${event}${holder ? ` → ${holder}` : ""}`);
  if (event === "revoked") log(t("lease_revoked"));
  renderLease();
};
$("btn-lease").onclick = async () => {
  try {
    if (phone.leaseHolder === phone.clientName) await phone.releaseLease();
    else if (!(await phone.acquireLease())) log(`${t("lease_denied")} ${phone.leaseHolder || "?"}`);
  } catch (err) { log(`lease: ${err}`); }
  renderLease();
};

// refresh: capabilities (specs + current values) straight from the phone
$("btn-refresh").onclick = async () => {
  try { const caps = await phone.fetchCapabilities(); panel.render(caps, phone.config); applyModeFromConfig(phone.config); log(`config v${phone.config?.config_version ?? "?"}`); }
  catch (err) { log(`refresh failed: ${err}`); }
};

// profiles (same YAML files as `imuninn profile apply / save`)
const profileSel = $<HTMLSelectElement>("profile");
for (const name of Object.keys(BUILTIN)) { const o = document.createElement("option"); o.value = name; o.textContent = name; profileSel.append(o); }
async function applyProfileText(text: string, name: string): Promise<void> {
  let patch: DeviceConfig;
  try { patch = toPatch(parseProfile(text), phone.capabilities); }
  catch (err) { log(`${t("profile_bad")} (${name}): ${err instanceof Error ? err.message : err}`); return; }
  const r = await applyPatch(patch, `profile ${name}`);
  if (r) log(`${t("profile_applied")}: ${name} · config v${r.config_version}`);
}
// Profiles stored on the phone (protocol v8): Advanced section.
const phoneProfileSel = $<HTMLSelectElement>("phone-profile");
function renderPhoneProfiles(names: string[]): void {
  const keep = phoneProfileSel.value;
  phoneProfileSel.innerHTML = "";
  for (const n of names) { const o = document.createElement("option"); o.value = n; o.textContent = n; phoneProfileSel.append(o); }
  if (names.includes(keep)) phoneProfileSel.value = keep;
  const empty = !names.length || !phone.open;
  $<HTMLButtonElement>("btn-phone-profile-apply").disabled = empty;
  $<HTMLButtonElement>("btn-profile-delete").disabled = empty;
  phoneProfileSel.disabled = empty;
}
async function loadPhoneProfiles(): Promise<void> {
  if (!advancedReady()) { renderPhoneProfiles([]); return; }
  try { renderPhoneProfiles(await phone.phoneProfiles()); } catch (err) { log(`phone profiles: ${err}`); }
}
function phoneErr(what: string, err: unknown): void {
  log(err instanceof LeaseError ? `${t("lease_blocked")}: ${err.message}` : `${what}: ${err instanceof Error ? err.message : err}`);
}
$("btn-profile-apply").onclick = () => void applyProfileText(BUILTIN[profileSel.value], profileSel.value);
$("btn-phone-profile-apply").onclick = async () => {
  const name = phoneProfileSel.value;
  if (!name) return;
  try {
    const r = await phone.applyPhoneProfile(name);
    for (const f of r.fields) log(`${f.key} ${STATUS[f.status] ?? f.status}${f.reason ? ` (${f.reason})` : ""}`);
    log(`${t("profile_applied")}: ${name} · config v${r.config_version}${r.session_restarted ? ` · ${t("session_restarted")}` : ""}`);
  } catch (err) { phoneErr(`apply ${name}`, err); }
};
$("btn-profile-phone-save").onclick = async () => {
  const name = prompt(t("profile_phone_name"), `${(phone.device?.device_name || "pc").replace(/[^\w.-]+/g, "_")}`)?.trim();
  if (!name) return;
  try { renderPhoneProfiles(await phone.savePhoneProfile(name)); phoneProfileSel.value = name; log(`${t("profile_phone_save")}: ${name}`); }
  catch (err) { phoneErr(`save ${name}`, err); }
};
$("btn-profile-delete").onclick = async () => {
  const name = phoneProfileSel.value;
  if (!name || !confirm(`${t("profile_phone_delete")}: ${name}?`)) return;
  try { renderPhoneProfiles(await phone.deletePhoneProfile(name)); log(`${t("profile_deleted")}: ${name}`); }
  catch (err) { phoneErr(`delete ${name}`, err); }
};
$<HTMLInputElement>("profile-file").onchange = async (e) => {
  const input = e.target as HTMLInputElement;
  const f = input.files?.[0];
  input.value = "";
  if (f) await applyProfileText(await f.text(), f.name);
};
function download(name: string, text: string, type: string): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
$("btn-profile-save").onclick = async () => {
  try {
    const cfg = await phone.fetchConfig();
    const name = `${(phone.device?.device_name || "phone").replace(/[^\w.-]+/g, "_")}-v${cfg.config_version ?? 0}`;
    download(`${name}.yaml`, dumpProfile(fromConfig(cfg, name)), "text/yaml");
  } catch (err) { log(`save profile failed: ${err}`); }
};

// clock
function renderClock(): void {
  const c = phone.open ? phone.clock : null;
  // The offset itself (wall clock minus the phone's monotonic clock) is only meaningful to code;
  // what a person can judge is how tight the estimate is.
  const el = $("clock-info");
  el.textContent = c ? `${t("clock_synced")} · RTT ${(Number(c.rttNs) / 1e6).toFixed(2)} ms` : "";
  el.title = c ? `${t("clock_offset")} ${(Number(c.offsetNs) / 1e9).toFixed(6)} s` : "";
}
$("btn-sync").onclick = async () => {
  const b = $<HTMLButtonElement>("btn-sync");
  b.disabled = true;
  try { if (!(await phone.timeSync())) log(t("clock_failed")); }
  catch (err) { log(`${t("clock_failed")}: ${err}`); }
  b.disabled = !phone.open;
  renderClock();
};

// recording: on the phone (SessionControl START/STOP_RECORDING) and here (MCAP)
let phoneRecording = false;
let recorder: McapRecorder | null = null;
function renderRecButtons(): void {
  const p = $("btn-phone-rec"), m = $("btn-mcap-rec");
  p.textContent = phoneRecording ? t("phone_rec_stop") : t("phone_rec_start");
  p.classList.toggle("recording", phoneRecording);
  m.textContent = recorder ? t("mcap_rec_stop") : t("mcap_rec_start");
  m.classList.toggle("recording", !!recorder);
}
function renderRecInfo(): void {
  $("rec-info").textContent = recorder
    ? `${recorder.seconds.toFixed(0)} s · ${recorder.count.toLocaleString()} ${t("rec_messages")} · ${(recorder.bytes / 1e6).toFixed(1)} MB` : "";
}
$("btn-phone-rec").onclick = async () => {
  const want = !phoneRecording;
  try {
    const st = want ? await phone.startRecording() : await phone.stopRecording();
    phoneRecording = st ? st.recording : want;   // v8 answers with the phone's state
    log(phoneRecording ? `phone recording: start${st?.recording_file ? ` · ${st.recording_file}` : ""}` : "phone recording: stop");
  } catch (err) { phoneErr("phone recording", err); }
  renderRecButtons();
  if (!phoneRecording) void loadRecordings();
};

// session state (protocol v8). Device card: whether capture runs / records and any error
// (errors are never hidden). Advanced: lease, remote control, black screen, clients and drops.
function rowsInto(box: HTMLElement) {
  return (k: string, v: string, cls = "") => {
    const r = document.createElement("div"); r.className = "row";
    const a = document.createElement("span"); a.className = "k"; a.textContent = k;
    const b = document.createElement("span"); b.className = `v ${cls}`; b.textContent = v;
    r.append(a, b); box.append(r);
  };
}
function renderSession(st: SessionState | null): void {
  const box = $("session"), adv = $("session-detail");
  box.innerHTML = ""; adv.innerHTML = "";
  if (!st) return;
  const row = rowsInto(box);
  row(t("sess_session"), `${st.session_running ? t("sess_running") : st.previewing ? t("sess_preview") : t("sess_stopped")} · ${st.mode}`,
    st.session_running ? "ok" : "");
  if (st.recording) row(t("sess_recording"), `${st.recording_file} · ${(st.recording_bytes / 1e6).toFixed(1)} MB`);
  if (st.last_error) row(t("sess_error"), st.last_error, "warn");
  if (st.server_error) row(t("sess_server_error"), st.server_error, "warn");
  const more = rowsInto(adv);
  more(t("sess_lease"), `${st.writer || t("lease_free")}${st.remote_controlled ? ` · ${t("sess_remote")}` : ""}`);
  if (st.black_screen) more(t("sess_black"), "✓");
  if (!st.recording && st.recording_file) more(t("sess_recording"), `${t("sess_rec_off")} · ${st.recording_file}`);
  more(t("sess_clients"), String(st.clients.length));
  for (const c of st.clients) {
    const drops = c.udp_dropped + c.tcp_dropped;
    more(`#${c.id} ${c.name}${c.writer ? " ✎" : ""}`, `${c.host} · ${t("n_streams").replace("{n}", String(c.subscribed.length))}${drops ? ` · ${t("dropped")} udp ${c.udp_dropped} / tcp ${c.tcp_dropped}` : ""}`, drops ? "warn" : "");
  }
}
// Actual camera state from DeviceHealth.camera (Advanced).
function renderCameraState(c: CameraState | null | undefined): void {
  const box = $("camera-state");
  box.innerHTML = "";
  const row = rowsInto(box);
  if (!c) { if (phone.open) row(t("adv_camera"), t("cam_none")); return; }
  row(t("cam_focus"), `${c.focus_mode}${c.adjusting_focus ? " …" : ""} · lens ${c.lens_position.toFixed(2)}`);
  row(t("cam_exposure"), `${c.exposure_mode} · ISO ${c.iso.toFixed(0)} · ${c.exposure_ms.toFixed(2)} ms${c.exposure_bias ? ` · ${c.exposure_bias > 0 ? "+" : ""}${c.exposure_bias.toFixed(1)} EV` : ""}`);
  row(t("cam_wb"), `${c.wb_mode}${c.wb_temperature_k > 0 ? ` · ${c.wb_temperature_k.toFixed(0)} K · tint ${c.wb_tint.toFixed(0)}` : ""}`);
  const other = [`zoom ${(c.zoom || 1).toFixed(2)}×`, c.torch ? "torch" : "", c.hdr ? "HDR" : "", c.low_light_boost ? "low-light" : "",
    c.stabilization ? `stab ${c.stabilization}` : ""].filter(Boolean).join(" · ");
  row(t("cam_other"), other);
}
// Advanced section: collapsed by default, open state remembered per browser.
const advanced = $<HTMLDetailsElement>("card-advanced");
try { advanced.open = localStorage.getItem("imuninn.advanced") === "1"; } catch { /* storage blocked */ }
advanced.addEventListener("toggle", () => {
  try { localStorage.setItem("imuninn.advanced", advanced.open ? "1" : "0"); } catch { /* storage blocked */ }
  if (advanced.open) { void loadPhoneProfiles(); void loadRecordings(); }
});
function advancedReady(): boolean { return phone.open && phone.phoneProtocol >= 8; }
function renderAdvancedAvailability(): void {
  const ok = advancedReady();
  $("adv-v8").hidden = ok || !phone.open;
  for (const id of ["btn-profile-phone-save", "btn-recordings"]) $<HTMLButtonElement>(id).disabled = !ok;
  if (!ok) { renderPhoneProfiles([]); $("recordings").innerHTML = ""; }
}
let lastSessionError = "";
let lastSessionRecording: boolean | null = null;
phone.onSessionState = (st) => {
  if (st.recording !== phoneRecording) { phoneRecording = st.recording; renderRecButtons(); }
  if (lastSessionRecording === true && !st.recording) void loadRecordings();   // a recording just finished
  lastSessionRecording = st.recording;
  renderedRunning = null;
  // Errors always reach the log too, whatever is collapsed.
  const err = [st.last_error, st.server_error].filter(Boolean).join(" · ");
  if (err && err !== lastSessionError) log(`${t("sess_error")}: ${err}`);
  lastSessionError = err;
  renderSession(st); renderLease(); renderCaptureButton();
};

// recordings on the phone (protocol v8): list + chunked download
async function loadRecordings(): Promise<void> {
  if (!advancedReady()) return;
  const box = $("recordings");
  let files;
  try { files = await phone.listRecordings(); } catch (err) { log(`recordings: ${err}`); return; }
  box.innerHTML = "";
  if (!files.length) { const c = document.createElement("div"); c.className = "caption"; c.textContent = t("recordings_empty"); box.append(c); return; }
  for (const f of files) {
    const r = document.createElement("div"); r.className = "row";
    const a = document.createElement("span"); a.className = "k num";
    a.textContent = `${f.name} · ${(f.bytes / 1e6).toFixed(1)} MB${f.modified_unix_ms ? ` · ${new Date(f.modified_unix_ms).toLocaleString()}` : ""}`;
    const b = document.createElement("button"); b.className = "btn ghost small";
    b.textContent = f.active ? t("rec_active") : t("rec_download");
    b.disabled = f.active;
    b.onclick = async () => {
      b.disabled = true;
      try {
        const blob = await phone.downloadRecording(f.name, (done, total) => { b.textContent = `${Math.round((100 * done) / (total || 1))}%`; });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url; link.download = f.name; document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10_000);
        log(`${t("rec_downloaded")}: ${f.name}`);
      } catch (err) { phoneErr(`download ${f.name}`, err); }
      b.textContent = t("rec_download"); b.disabled = false;
    };
    r.append(a, b); box.append(r);
  }
}
$("btn-recordings").onclick = () => void loadRecordings();
async function stopMcapRecording(): Promise<void> {
  const r = recorder;
  if (!r) return;
  recorder = null; phone.onRaw = null; renderRecButtons();
  try { await r.stop(); log(`${t("rec_saved")}: ${r.name} · ${r.count.toLocaleString()} ${t("rec_messages")} · ${(r.bytes / 1e6).toFixed(1)} MB`); }
  catch (err) { log(`${t("rec_failed")}: ${err}`); }
}
$("btn-mcap-rec").onclick = async () => {
  if (recorder) { await stopMcapRecording(); return; }
  try {
    const r = await McapRecorder.start(phone.deviceBytes, phone.capabilitiesBytes);
    if (r.inMemory) log(t("rec_memory"));
    if (phone.config) r.writeConfig(phone.config);
    recorder = r;
    phone.onRaw = (kind, payload, body) => {
      if (kind === "config_changed") return;   // recorded from the control channel below
      r.write(kind, payload, (body.msg as any).header?.device_time_ns ?? 0, phone.clock?.offsetNs ?? null);
      if (r.error && recorder === r) void stopMcapRecording();
    };
    log(`recording to ${r.name}`);
  } catch (err) { if ((err as any)?.name !== "AbortError") log(`${t("rec_failed")}: ${err}`); }
  renderRecButtons();
};

setPhoneControls(false); renderLease(); renderRecButtons();

// device identity (Welcome.device)
function renderDeviceInfo(): void {
  const d = phone.open ? phone.device : null;
  const box = $("device-info");
  box.innerHTML = "";
  if (!d) return;
  const row = (k: string, v: string) => {
    const r = document.createElement("div"); r.className = "row";
    const a = document.createElement("span"); a.className = "k"; a.textContent = k;
    const b = document.createElement("span"); b.className = "v"; b.textContent = v;
    r.append(a, b); box.append(r);
  };
  row(t("dev_model"), `${d.model ?? "?"}${d.has_lidar ? " · LiDAR" : ""}`);
  row(t("dev_os"), `${["", "iOS", "Android"][d.platform ?? 0] ?? ""} ${d.os_version ?? ""}`.trim());
  row(t("dev_app"), d.app_version ?? "?");
  row(t("dev_protocol"), `v${d.protocol_version ?? "?"}`);
  row(t("dev_id"), d.device_id ?? "?");
  row(t("dev_client"), `${phone.clientName} · #${phone.clientId}`);
}

live.onStatus = (s) => { statusFromSource(s); log(s); };
live.onBody = handle;
live.onClose = onLiveClosed;
live.onWelcome = (w: Welcome) => {
  const d = w.device;
  onLiveReady(`${d.device_name ?? ""} ${d.model ?? ""}${d.has_lidar ? " · LiDAR" : ""} · ${w.mode === "replay" ? t("replay") : t("via_relay")}`,
    w.streams.map((s) => s.stream_id), new Set(w.subscribed), w.mode === "live", !!d.has_lidar, !!w.depth_enabled,
    (id, on) => live.subscribe([id], !on));
  log(`welcome: ${JSON.stringify(d)}`);
};

phone.onStatus = (s) => { statusFromSource(s); log(s); };
phone.onBody = handle;
phone.onClose = onLiveClosed;
phone.onConfig = (cfg) => {
  log(`config v${cfg?.config_version ?? "?"}`);
  applyModeFromConfig(cfg); panel.sync(cfg);
  recorder?.writeConfig(cfg);
};
phone.onWelcome = (w: PhoneWelcome) => {
  const d: any = w.device;
  const depthOn = !!(w.config?.streams ?? []).find((s: any) => s.stream_id === "depth" && s.enabled);
  const ids = w.streams.map((s) => s.stream_id);
  const audioOn = ids.includes("audio") ? !!(w.config?.streams ?? []).find((s: any) => s.stream_id === "audio" && s.enabled) : null;
  // The phone lists a depth stream when it has LiDAR or TrueDepth; only iPhones have the latter.
  liveFrontDepth = ids.includes("depth") && (d.platform === 1 || d.platform === "PLATFORM_IOS");
  applyModeFromConfig(w.config);
  onLiveReady(`${d.device_name ?? ""} ${d.model ?? ""}${d.has_lidar ? " · LiDAR" : ""} · ${t("direct")}`, ids, new Set(ids), true, !!d.has_lidar, depthOn,
    (id, on) => phone.subscribe([id], !on), audioOn);
  setPhoneControls(true);
  panel.setEnabled(true); panel.render(w.capabilities, w.config); $("params-empty").hidden = true;
  renderLease(); renderDeviceInfo(); renderRecButtons();
  renderAdvancedAvailability(); renderCameraState(null);
  if (advanced.open) { void loadPhoneProfiles(); void loadRecordings(); }
  log(`welcome: ${JSON.stringify(d)} client_id=${w.client_id}`);
  // The handshake starts a time sync; show its result when it lands.
  setTimeout(renderClock, 1500);
};

$("btn-connect").onclick = () => {
  if (activeOpen()) { live.close(); phone.close(); onLiveClosed(); return; }
  stopReplay();
  resetViews();
  const target = wsUrl.value.trim();
  if (!target) { log(t("need_target")); return; }
  localStorage.setItem("imuninn.ws", target);
  if (isRelayUrl(target)) live.connect(target); else phone.connect(target);
};
// One button like the phone app: "start" while nothing flows, "stop" while it does.
let captureRunning = false;
let captureOptimisticUntil = 0;
let renderedRunning: boolean | null = null;
function dataFlowing(): boolean { return ["rgb", "ar_pose", "imu", "depth", "audio"].some((id) => (stats[id]?.hz ?? 0) > 0); }
function renderCaptureButton(): void {
  // v8 phones say whether the session runs; older ones (and the relay) are judged by the data flow.
  const st = phone.open ? phone.sessionState : null;
  const running = st ? st.session_running : dataFlowing() || performance.now() < captureOptimisticUntil;
  if (running === renderedRunning) return;
  renderedRunning = running;
  captureRunning = running;
  const b = $<HTMLButtonElement>("btn-start");
  b.textContent = running ? t("stop") : t("start");
  b.className = `btn ${running ? "danger" : "primary"}`;
}
$("btn-start").onclick = async () => {
  const src = phone.open ? phone : live;
  try {
    if (captureRunning) { await src.stop(); captureOptimisticUntil = 0; for (const s of Object.values(stats)) s.reset(); }
    else { captureOptimisticUntil = performance.now() + 2000; await src.start(); }
  } catch (err) { captureOptimisticUntil = 0; phoneErr("session", err); }
  renderedRunning = null;
  renderCaptureButton();
};
$<HTMLSelectElement>("mode").onchange = async (e) => {
  const m = (e.target as HTMLSelectElement).value;
  if (phone.open) {
    if (!(await setParam("session.mode", m))) { applyModeFromConfig(phone.config); return; }
  } else live.set("session.mode", m);
  sessionMode = m; updateDepthToggle();
};
$<HTMLInputElement>("depth-enable").onchange = async (e) => {
  const on = (e.target as HTMLInputElement).checked;
  if (phone.open) { if (!(await setParam("depth.enabled", on))) applyModeFromConfig(phone.config); }
  else live.set("depth.enabled", on);
};

$<HTMLInputElement>("audio-enable").onchange = async (e) => {
  const on = (e.target as HTMLInputElement).checked;
  if (!phone.open) return;
  if (!(await setParam("audio.enabled", on))) applyModeFromConfig(phone.config);
};
function renderListen(): void { $("btn-listen").textContent = player.enabled ? t("audio_mute") : t("audio_listen"); }
$("btn-listen").onclick = async () => {
  try { if (player.enabled) await player.disable(); else await player.enable(); }
  catch (err) { log(`audio output: ${err}`); }
  renderListen();
};

function renderStreamToggles(ids: string[], on: Set<string>, cb: (id: string, on: boolean) => void): void {
  const box = $("streams");
  box.innerHTML = "";
  for (const id of ids) {
    const chip = document.createElement("button");
    chip.className = `chip${on.has(id) ? " on" : ""}`;
    chip.textContent = id.replace(/^\//, "");
    chip.onclick = () => { const now = !chip.classList.contains("on"); chip.classList.toggle("on", now); cb(id, now); };
    box.append(chip);
  }
}

// ---------------------------------------------------------------- MCAP replay
let mcap: McapSource | null = null;
let replayGen = 0;           // bumped to cancel the running loop
let playing = false;
let speed = 1;
let positionNs = 0n;         // current replay time (log time)
let enabledTopics = new Set<string>();
const seek = $<HTMLInputElement>("seek");
const playBtn = $<HTMLButtonElement>("btn-play");
$<HTMLSelectElement>("speed").onchange = (e) => { speed = Number((e.target as HTMLSelectElement).value); restartReplay(); };

function fmtT(ns: bigint): string { return (Number(ns - (mcap?.startNs ?? 0n)) / 1e9).toFixed(2); }

function stopReplay(): void { replayGen++; playing = false; playBtn.textContent = "▶"; }

async function runReplay(from: bigint): Promise<void> {
  if (!mcap) return;
  const gen = ++replayGen;
  playing = true; playBtn.textContent = "⏸";
  video.reset();
  const topics = [...enabledTopics];
  const wall0 = performance.now();
  let t0: bigint | null = null;
  let lastUi = 0;
  for await (const m of mcap.messages(from, topics)) {
    if (gen !== replayGen) return;
    t0 ??= m.logTimeNs;
    positionNs = m.logTimeNs;
    if (speed > 0) {
      const target = wall0 + Number(m.logTimeNs - t0) / 1e6 / speed;
      const wait = target - performance.now();
      if (wait > 2) await new Promise((r) => setTimeout(r, wait));
      if (gen !== replayGen) return;
    } else if (performance.now() - lastUi > 16) {
      await new Promise((r) => setTimeout(r, 0)); // let the page breathe
      if (gen !== replayGen) return;
    }
    handle(m.body);
    const now = performance.now();
    if (now - lastUi > 100) {
      lastUi = now;
      seek.value = String(Math.round((Number(positionNs - mcap.startNs) / Number(mcap.endNs - mcap.startNs || 1n)) * 1000));
      $("time-label").textContent = `${fmtT(positionNs)} / ${mcap.durationS.toFixed(1)} s`;
    }
  }
  if (gen === replayGen) { playing = false; playBtn.textContent = "▶"; setStatus(t("replay_done"), "muted"); }
}

function restartReplay(): void { if (mcap && playing) void runReplay(positionNs); }

playBtn.onclick = () => { if (playing) stopReplay(); else void runReplay(positionNs); };
seek.oninput = () => {
  if (!mcap) return;
  const frac = Number(seek.value) / 1000;
  positionNs = mcap.startNs + BigInt(Math.round(frac * Number(mcap.endNs - mcap.startNs)));
  $("time-label").textContent = `${fmtT(positionNs)} / ${mcap.durationS.toFixed(1)} s`;
};
seek.onchange = () => { if (mcap) { resetViews(); void runReplay(positionNs); } };

$<HTMLInputElement>("file-input").onchange = async (e) => {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (!f) return;
  live.close(); phone.close(); onLiveClosed();
  stopReplay(); resetViews();
  try {
    mcap = await McapSource.open(f);
  } catch (err) { log(`${t("open_failed")}: ${err}`); return; }
  enabledTopics = new Set(mcap.topics);
  $("device-name").textContent = f.name;
  setStatus(`${t("st_replay")} · ${f.name}`, "ok");
  log(`${f.name}: ${mcap.durationS.toFixed(1)} s, ` + Object.entries(mcap.counts).map(([t, n]) => `${t} ${n}`).join(", "));
  renderStreamToggles(mcap.topics, enabledTopics, (id, on) => { if (on) enabledTopics.add(id); else enabledTopics.delete(id); restartReplay(); });
  seek.disabled = false; playBtn.disabled = false;
  positionNs = mcap.startNs;
  void runReplay(positionNs);
};

// drag & drop anywhere
document.body.addEventListener("dragover", (e) => e.preventDefault());
document.body.addEventListener("drop", (e) => {
  e.preventDefault();
  const f = e.dataTransfer?.files?.[0];
  if (!f) return;
  const input = $<HTMLInputElement>("file-input");
  const dt = new DataTransfer(); dt.items.add(f); input.files = dt.files;
  input.dispatchEvent(new Event("change"));
});
