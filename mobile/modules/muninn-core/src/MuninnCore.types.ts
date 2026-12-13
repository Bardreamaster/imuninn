export type Platform = "ios" | "android";

export interface DeviceInfo {
  deviceId: string;
  deviceName: string;
  /** Hardware identifier, e.g. "iPhone18,1". */
  model: string;
  /** Marketing name, e.g. "iPhone 17 Pro". */
  marketingName: string;
  platform: Platform;
  osVersion: string;
  protocolVersion: number;
  appVersion: string;
  hasLidar: boolean;
  arSupported: boolean;
}

export type TrackingState = "none" | "limited" | "normal";

export interface ClientStatus {
  id: number;
  name: string;
  host: string;
  subscribed: string[];
  udpDropped: number;
  tcpDropped: number;
  writer: boolean;
}

/** Throttled status from native (§4.3): 5 Hz, never per-sample. */
export interface StatusEvent {
  /** "starting" | "listening" | "stopped" | "failed" */
  server: string;
  /** Last listener error, if any (short text). */
  serverError: string;
  serviceName: string;
  /** "en0 10.0.0.5" per interface, Wi-Fi first. */
  addresses: string[];
  controlPort: number;
  tcpPort: number;
  clients: ClientStatus[];
  mode: "ar" | "camera";
  sessionRunning: boolean;
  /** Camera running (preview-only or session). */
  previewing: boolean;
  tracking: TrackingState;
  poseHz: number;
  imuHz: number;
  videoHz: number;
  depthHz: number;
  audioHz: number;
  gpsHz: number;
  baroHz: number;
  videoKbps: number;
  encoderDropped: number;
  /** Current video format in sensor orientation (width > height). 0 when unknown. */
  frameWidth: number;
  frameHeight: number;
  recording: boolean;
  recordingFile: string;
  recordingBytes: number;
  configVersion: number;
  remoteControlled: boolean;
  /** session.black_screen in effect (set from the phone button or remotely). */
  blackScreen: boolean;
  /** Config lease holder (PC client name); empty when free. */
  writer: string;
  lastError: string;
  /** Actual state of the active camera read back from the device (same as DeviceHealth.camera); null when no camera runs. */
  camera: CameraState | null;
}

/** What the capture device is really doing, which can differ from the requested rgb.* settings. */
export interface CameraState {
  /** "continuous_auto" | "auto" | "locked" | "unknown" */
  focusMode: string;
  /** 0..1 like rgb.lens_position (0 near, 1 far); -1 unknown. */
  lensPosition: number;
  adjustingFocus: boolean;
  iso: number;
  exposureMs: number;
  /** "continuous_auto" | "auto" | "locked" | "custom" | "off" | "unknown" */
  exposureMode: string;
  /** "continuous_auto" | "auto" | "locked" | "off" | "unknown" */
  wbMode: string;
  /** Kelvin; 0 unknown. */
  wbTemperatureK: number;
  wbTint: number;
  /** Exposure compensation actually applied (EV). */
  exposureBias: number;
  zoom: number;
  torch: boolean;
  hdr: boolean;
  lowLightBoost: boolean;
  /** "off" | "standard" | "cinematic" | "auto" | "" (unknown / AR mode) */
  stabilization: string;
}

export type ParamKind = "bool" | "int" | "float" | "enum" | "string" | "unknown";
export type ParamValue = boolean | number | string | null;

/** Self-describing parameter (§6.8); UI controls are generated from this. */
export interface ParamSpec {
  key: string;
  label: string;
  unit: string;
  kind: ParamKind;
  apply: "immediate" | "restart";
  min: number;
  max: number;
  step: number;
  choices: string[];
  current: ParamValue;
  default: ParamValue;
  readOnly: boolean;
}

export interface StreamDescriptor {
  streamId: string;
  kind: "imu" | "pose" | "video" | "depth" | "other";
  params: ParamSpec[];
}

export interface StreamConfig {
  enabled: boolean;
  params: Record<string, ParamValue>;
}

export interface DeviceConfig {
  configVersion: number;
  mode: "ar" | "camera";
  /** Session-level parameters other than mode (e.g. black_screen). */
  session: Record<string, ParamValue>;
  streams: Record<string, StreamConfig>;
}

export interface Capabilities {
  streams: StreamDescriptor[];
  sessionParams: ParamSpec[];
  config: DeviceConfig;
}

export interface ConfigPatch {
  mode?: "ar" | "camera";
  session?: Record<string, ParamValue>;
  streams?: Record<string, { enabled?: boolean; params?: Record<string, ParamValue> }>;
}

export interface ConfigResult {
  configVersion: number;
  sessionRestarted: boolean;
  fields: { key: string; status: "applied" | "clamped" | "rejected" | "unknown"; effective: ParamValue; reason: string }[];
}

export type MuninnCoreEvents = {
  onStatus: (e: StatusEvent) => void;
  onConfig: (e: { config: DeviceConfig }) => void;
  /** Throttled (~2 Hz) signal that the user touched the screen anywhere (incl. modals) or edited text. */
  onUserActivity: () => void;
};
