// Direct source (protocol v5): the browser talks to the phone itself, exactly like the
// Python client — control WebSocket with protobuf ControlMessage, then a second WebSocket
// to the same port announced with "IMDATA01" + uint32 LE client_id, on which every
// subscribed stream arrives as binary DataMessage frames.
//
// The control surface mirrors imuninn.PhoneClient (host/python/src/imuninn/client.py):
// set / setConfig, fetchCapabilities / fetchConfig, subscribe, start / stop,
// startRecording / stopRecording, acquireLease / releaseLease, timeSync.
import { decodeDataMessage, T, type Body } from "./proto";

export const PROTOCOL_VERSION = 9;
const TRANSPORT_WEBSOCKET = 3;
const MAGIC = new TextEncoder().encode("IMDATA01");

export type Scalar = boolean | number | string;
export interface PbValue { b?: boolean; i?: number; f?: number; s?: string }
export interface ParamSpec {
  key: string; label: string; unit: string;
  kind: number;              // 1 bool, 2 int, 3 float, 4 enum, 5 string
  apply: number;             // 1 immediate, 2 restarts the session
  min: number; max: number; step: number; choices: string[];
  current?: PbValue; default?: PbValue; read_only: boolean;
}
export interface StreamDescriptor { stream_id: string; kind: number; transport: number; params: ParamSpec[] }
export interface StreamConfig { stream_id: string; enabled?: boolean; params?: Record<string, PbValue> }
export interface DeviceConfig { config_version?: number; mode?: number; streams?: StreamConfig[]; session_params?: Record<string, PbValue> }
export interface Capabilities { device?: DeviceInfo; streams: StreamDescriptor[]; session_params: ParamSpec[]; config?: DeviceConfig }
export interface DeviceInfo { device_id?: string; device_name?: string; model?: string; platform?: number; os_version?: string; protocol_version?: number; app_version?: string; has_lidar?: boolean }
export interface FieldResult { key: string; status: number; effective?: PbValue; reason?: string }
export interface ConfigResult { config_version: number; fields: FieldResult[]; session_restarted: boolean }
export interface TimeSync { offsetNs: bigint; rttNs: bigint }
/** v8: what the phone's status screen shows (SessionState). Zero values are filled in. */
export interface ClientState { id: number; name: string; host: string; subscribed: string[]; udp_dropped: number; tcp_dropped: number; writer: boolean }
export interface SessionState {
  session_running: boolean; previewing: boolean; mode: string; tracking: number;
  recording: boolean; recording_file: string; recording_bytes: number;
  last_error: string; server_error: string; writer: string; remote_controlled: boolean;
  clients: ClientState[]; black_screen: boolean;
}
export interface RecordingInfo { name: string; bytes: number; modified_unix_ms: number; active: boolean }
/** Default ReadRecording chunk; the phone caps a chunk at 1 MiB. */
export const RECORDING_CHUNK = 256 * 1024;

export function fullSessionState(s: any): SessionState {
  return {
    session_running: !!s?.session_running, previewing: !!s?.previewing, mode: s?.mode ?? "", tracking: s?.tracking ?? 0,
    recording: !!s?.recording, recording_file: s?.recording_file ?? "", recording_bytes: Number(s?.recording_bytes ?? 0),
    last_error: s?.last_error ?? "", server_error: s?.server_error ?? "", writer: s?.writer ?? "", remote_controlled: !!s?.remote_controlled,
    black_screen: !!s?.black_screen,
    clients: (s?.clients ?? []).map((c: any) => ({ id: c.id ?? 0, name: c.name ?? "", host: c.host ?? "", subscribed: c.subscribed ?? [],
      udp_dropped: Number(c.udp_dropped ?? 0), tcp_dropped: Number(c.tcp_dropped ?? 0), writer: !!c.writer })),
  };
}

/** The phone answered with an Error (`code` is its HTTP-like code). */
export class PhoneError extends Error { constructor(message: string, readonly code = 0) { super(message); } }

export const KIND = { BOOL: 1, INT: 2, FLOAT: 3, ENUM: 4, STRING: 5 } as const;
export const APPLY_RESTART = 2;
export const STATUS = ["?", "applied", "clamped", "rejected"];
const LEASE = { REQUEST: 1, RELEASE: 2, GRANTED: 3, DENIED: 4, REVOKED: 5 } as const;

export interface PhoneWelcome {
  device: DeviceInfo;
  capabilities: Capabilities;
  streams: { stream_id: string; kind: number }[];
  config: DeviceConfig;
  client_id: number;
  protocol_version: number;
}

/** Raised by set / setConfig when another client holds the configuration lease (phone replied 409). */
export class LeaseError extends PhoneError { constructor(message: string) { super(message, 409); } }

/** Plain value of a protobuf Value (undefined when unset). */
export function valueOf(v: PbValue | undefined | null): Scalar | undefined {
  if (!v) return undefined;
  return v.b ?? v.i ?? v.f ?? v.s;
}

/** Scalar -> protobuf Value. `kind` (ParamSpec.kind) settles int vs float; without it integers go as int64. */
export function toValue(value: Scalar, kind?: number): PbValue {
  if (typeof value === "boolean") return { b: value };
  if (typeof value === "number") return kind === KIND.FLOAT || !Number.isInteger(value) ? { f: value } : { i: value };
  return { s: String(value) };
}

/** Dotted key -> partial DeviceConfig, same rules as PhoneClient.set(). */
export function patchFor(key: string, value: Scalar, kind?: number): DeviceConfig {
  const dot = key.indexOf(".");
  const head = dot < 0 ? key : key.slice(0, dot), rest = dot < 0 ? "" : key.slice(dot + 1);
  if (head === "session" && rest === "mode") return { mode: value === "camera" ? 2 : 1 };
  if (head === "session") return { session_params: { [rest]: toValue(value, kind) } };
  if (rest === "enabled") return { streams: [{ stream_id: head, enabled: !!value }] };
  return { streams: [{ stream_id: head, params: { [rest]: toValue(value, kind) } }] };
}

/** Wall clock in nanoseconds (sub-millisecond where the browser allows it). */
export function pcTimeNs(): bigint {
  return BigInt(Math.round((performance.timeOrigin + performance.now()) * 1000)) * 1000n;
}

export class PhoneSource {
  private control: WebSocket | null = null;
  private data: WebSocket | null = null;
  private nextRequest = 1;
  private pending = new Map<number, (m: any) => void>();
  private queue: Promise<unknown> = Promise.resolve();   // config writes go one at a time
  clientName = "web-viewer";
  device: DeviceInfo | null = null;
  capabilities: Capabilities | null = null;
  config: DeviceConfig | null = null;
  clientId = 0;
  leaseHolder = "";                 // "" = free
  phoneProtocol = 0;                // Welcome.protocol_version
  sessionState: SessionState | null = null;   // v8
  onSessionState: ((s: SessionState) => void) | null = null;
  clock: TimeSync | null = null;    // offsetNs = pc - device
  /** Protobuf-encoded DeviceInfo / Capabilities from the handshake (for recordings). */
  deviceBytes: Uint8Array | null = null;
  capabilitiesBytes: Uint8Array | null = null;
  onBody: ((b: Body) => void) | null = null;
  /** Every data frame as received: body kind + the still-encoded inner message. */
  onRaw: ((kind: Body["kind"], payload: Uint8Array, body: Body) => void) | null = null;
  onWelcome: ((w: PhoneWelcome) => void) | null = null;
  onStatus: ((s: string) => void) | null = null;
  onConfig: ((cfg: DeviceConfig) => void) | null = null;
  onCapabilities: ((c: Capabilities) => void) | null = null;
  onLease: ((holder: string, event: string) => void) | null = null;
  onClose: (() => void) | null = null;

  /** `target`: "host" or "host:port" (default port 7420). */
  connect(target: string): void {
    this.close();
    const [host, port] = target.includes(":") && !target.startsWith("[") ? target.split(":") : [target, "7420"];
    const url = `ws://${host}:${port}/`;
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    this.control = ws;
    this.onStatus?.(`connecting ${url}`);
    ws.onerror = () => this.onStatus?.("websocket error (is the app open and on the same Wi-Fi?)");
    ws.onclose = (e) => { this.onStatus?.(`closed (${e.code})`); this.data?.close(); this.data = null; this.reset(); this.onClose?.(); };
    ws.onopen = async () => {
      try {
        const w = await this.request({ hello: { client: { name: this.clientName, version: "0.4" }, udp_port: 0, protocol_version: PROTOCOL_VERSION, data_transport: TRANSPORT_WEBSOCKET } });
        if (!w.welcome) throw new Error(`expected welcome, got ${Object.keys(w).join(",")}`);
        const welcome = w.welcome;
        if (welcome.protocol_version !== PROTOCOL_VERSION) this.onStatus?.(`protocol mismatch: phone v${welcome.protocol_version}, page v${PROTOCOL_VERSION}`);
        this.clientId = welcome.client_id ?? 0;
        this.phoneProtocol = welcome.protocol_version ?? 0;
        this.device = welcome.device ?? {};
        this.adoptCapabilities(welcome.capabilities ?? {});
        this.deviceBytes = T.DeviceInfo.encode(T.DeviceInfo.fromObject(this.device!)).finish();
        this.openData(url, this.clientId);
        const streams = this.capabilities!.streams.map((s) => ({ stream_id: s.stream_id, kind: s.kind }));
        this.onWelcome?.({ device: this.device!, capabilities: this.capabilities!, streams, config: this.config!, client_id: this.clientId, protocol_version: welcome.protocol_version ?? 0 });
        this.subscribe(streams.map((s) => s.stream_id));
        this.onStatus?.("connected");
        void this.timeSync().catch(() => undefined);
      } catch (e) { this.onStatus?.(`handshake failed: ${e}`); ws.close(); }
    };
    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") return;
      const decoded = T.ControlMessage.decode(new Uint8Array(ev.data)) as any;
      // Time sync carries nanosecond wall-clock values beyond 2^53: keep those as strings.
      const m = T.ControlMessage.toObject(decoded, { longs: decoded.time_sync_pong ? String : Number, enums: Number, defaults: false, arrays: true, objects: true });
      const id = Number(m.request_id ?? 0);
      const cb = id ? this.pending.get(id) : undefined;
      if (cb) { this.pending.delete(id); cb(m); return; }
      if (m.config_changed) { this.config = m.config_changed.config ?? {}; this.onConfig?.(this.config!); }
      else if (m.error) this.onStatus?.(`phone error ${m.error.code}: ${m.error.message}`);
      else if (m.lease) this.onLeaseMessage(m.lease);
      else if (m.session_state) this.adoptSessionState(m.session_state);
    };
  }

  private adoptCapabilities(c: any): void {
    this.capabilitiesBytes = T.Capabilities.encode(T.Capabilities.fromObject(c)).finish();
    this.capabilities = { device: c.device, streams: c.streams ?? [], session_params: c.session_params ?? [], config: c.config };
    // Zero-valued fields are absent on the wire (proto3): give every spec its full shape.
    const full = (p: Partial<ParamSpec>): ParamSpec => ({ key: "", label: "", unit: "", kind: 0, apply: 0, min: 0, max: 0, step: 0, read_only: false, ...p, choices: p.choices ?? [] });
    this.capabilities.session_params = this.capabilities.session_params.map(full);
    for (const s of this.capabilities.streams) s.params = (s.params ?? []).map(full);
    this.config = c.config ?? {};
  }

  private onLeaseMessage(l: { action?: number; holder?: string }): void {
    const holder = l.holder ?? "";
    if (l.action === LEASE.GRANTED) this.leaseHolder = holder;
    else if (l.action === LEASE.RELEASE || l.action === LEASE.REVOKED) this.leaseHolder = "";
    this.emitLease(["", "request", "release", "granted", "denied", "revoked"][l.action ?? 0] ?? String(l.action));
  }

  /** The phone both replies to and broadcasts a lease change: report each change once. */
  private lastLease = "";
  private lastLeaseAt = 0;
  private emitLease(event: string): void {
    const sig = `${event}:${this.leaseHolder}`, now = performance.now();
    if (sig === this.lastLease && now - this.lastLeaseAt < 1000) return;
    this.lastLease = sig; this.lastLeaseAt = now;
    this.onLease?.(this.leaseHolder, event);
  }

  private reset(): void {
    for (const cb of this.pending.values()) cb({ error: { code: 0, message: "connection closed" } });
    this.pending.clear();
    this.leaseHolder = ""; this.clock = null; this.sessionState = null; this.phoneProtocol = 0;
  }

  private adoptSessionState(s: any): SessionState {
    const st = fullSessionState(s);
    this.sessionState = st;
    if (st.writer !== this.leaseHolder) { this.leaseHolder = st.writer; this.emitLease(st.writer ? "granted" : "release"); }
    this.onSessionState?.(st);
    return st;
  }

  /** Throws PhoneError / LeaseError for an Error reply, else returns the body `want`. */
  private static body(r: any, want: string, lease = false): any {
    if (r.error) {
      if (lease && r.error.code === 409) throw new LeaseError(r.error.message);
      throw new PhoneError(r.error.message || `error ${r.error.code}`, r.error.code ?? 0);
    }
    if (!(want in r)) throw new PhoneError(`expected ${want}, got ${Object.keys(r).join(",")}`);
    return r[want];
  }

  private need(version: number, what: string): void {
    if (this.phoneProtocol && this.phoneProtocol < version) throw new PhoneError(`${what} needs protocol v${version}; the phone speaks v${this.phoneProtocol}`);
  }

  private openData(url: string, clientId: number): void {
    const d = new WebSocket(url);
    d.binaryType = "arraybuffer";
    this.data = d;
    d.onopen = () => {
      const hello = new Uint8Array(MAGIC.length + 4);
      hello.set(MAGIC);
      new DataView(hello.buffer).setUint32(MAGIC.length, clientId, true);
      d.send(hello);
    };
    d.onmessage = (ev) => {
      if (typeof ev.data === "string") return;
      const bytes = new Uint8Array(ev.data);
      const body = decodeDataMessage(bytes);
      if (!body) return;
      // Recording first: a display error must not cost a recorded sample.
      if (this.onRaw) { const inner = innerMessage(bytes); if (inner) this.onRaw(body.kind, inner, body); }
      this.onBody?.(body);
    };
    d.onclose = () => { if (this.data === d) { this.data = null; this.onStatus?.("data channel closed"); } };
  }

  private sendControl(msg: object): number {
    const id = this.nextRequest++;
    const payload = T.ControlMessage.encode(T.ControlMessage.fromObject({ request_id: id, ...msg })).finish();
    this.control?.send(payload);
    return id;
  }

  private request(msg: object, timeoutMs = 5000): Promise<any> {
    return new Promise((resolve, reject) => {
      if (this.control?.readyState !== WebSocket.OPEN) { reject(new Error("not connected")); return; }
      const id = this.sendControl(msg);
      const t = setTimeout(() => { this.pending.delete(id); reject(new Error("timeout")); }, timeoutMs);
      this.pending.set(id, (m) => { clearTimeout(t); resolve(m); });
    });
  }

  // ---------------------------------------------------------------- session
  subscribe(streams: string[], unsubscribe = false): void { this.sendControl({ subscribe: { stream_ids: streams, unsubscribe } }); }
  /** SessionControl; from v8 the phone answers with the resulting SessionState (null before v8). */
  private async session(action: number): Promise<SessionState | null> {
    if (this.phoneProtocol && this.phoneProtocol < 8) { this.sendControl({ session_control: { action } }); return null; }
    const r = await this.request({ session_control: { action } });
    return this.adoptSessionState(PhoneSource.body(r, "session_state", true));
  }
  start(): Promise<SessionState | null> { return this.session(1); }
  stop(): Promise<SessionState | null> { return this.session(2); }
  /** Phone-side recording (.imuninn file in the app's Documents). */
  startRecording(): Promise<SessionState | null> { return this.session(3); }
  stopRecording(): Promise<SessionState | null> { return this.session(4); }

  // ---------------------------------------------------------------- phone profiles (v8)
  async phoneProfiles(): Promise<string[]> {
    this.need(8, "phone profiles");
    return PhoneSource.body(await this.request({ list_profiles: {} }), "profile_list").names ?? [];
  }
  async savePhoneProfile(name: string): Promise<string[]> {
    this.need(8, "phone profiles");
    return PhoneSource.body(await this.request({ save_profile: { name } }), "profile_list", true).names ?? [];
  }
  async applyPhoneProfile(name: string): Promise<ConfigResult> {
    this.need(8, "phone profiles");
    const r = PhoneSource.body(await this.request({ apply_profile: { name } }), "config_result", true);
    const res: ConfigResult = { config_version: r.config_version ?? 0, fields: r.fields ?? [], session_restarted: !!r.session_restarted };
    if (this.config && res.config_version) this.config.config_version = res.config_version;
    return res;
  }
  async deletePhoneProfile(name: string): Promise<string[]> {
    this.need(8, "phone profiles");
    return PhoneSource.body(await this.request({ delete_profile: { name } }), "profile_list", true).names ?? [];
  }

  // ---------------------------------------------------------------- phone recordings (v8)
  async listRecordings(): Promise<RecordingInfo[]> {
    this.need(8, "listing recordings");
    const l = PhoneSource.body(await this.request({ list_recordings: {} }), "recording_list");
    return (l.files ?? []).map((f: any) => ({ name: f.name ?? "", bytes: Number(f.bytes ?? 0), modified_unix_ms: Number(f.modified_unix_ms ?? 0), active: !!f.active }));
  }
  /** Pull a recording chunk by chunk; `progress(done, total)` after each. The file being recorded is refused (409). */
  async downloadRecording(name: string, progress?: (done: number, total: number) => void, chunk = RECORDING_CHUNK): Promise<Blob> {
    this.need(8, "downloading recordings");
    const parts: Uint8Array[] = [];
    let offset = 0, total = 0;
    for (;;) {
      const c = PhoneSource.body(await this.request({ read_recording: { name, offset, length: chunk } }, 30_000), "recording_chunk");
      if (Number(c.offset ?? 0) !== offset) throw new PhoneError(`phone returned offset ${c.offset}, asked ${offset}`);
      const data: Uint8Array = c.data ?? new Uint8Array(0);
      parts.push(data);
      offset += data.length;
      total = Number(c.total_bytes ?? 0);
      progress?.(offset, total);
      if (c.eof || !data.length) break;
    }
    if (offset !== total) throw new PhoneError(`short download: ${offset} of ${total} bytes`);
    return new Blob(parts as BlobPart[], { type: "application/octet-stream" });
  }

  // ---------------------------------------------------------------- configuration
  /** Parameter specs + current config, re-read from the phone. */
  async fetchCapabilities(): Promise<Capabilities> {
    const r = await this.request({ get_capabilities: {} });
    if (!r.capabilities) throw new Error(r.error?.message ?? "no capabilities in reply");
    this.adoptCapabilities(r.capabilities);
    this.onCapabilities?.(this.capabilities!);
    return this.capabilities!;
  }

  async fetchConfig(): Promise<DeviceConfig> {
    const r = await this.request({ get_config: {} });
    if (!r.config) throw new Error(r.error?.message ?? "no config in reply");
    this.config = r.config;
    this.onConfig?.(this.config!);
    return this.config!;
  }

  /** Send a partial config. Rejects with LeaseError on 409, Error on other phone errors. */
  setConfig(patch: DeviceConfig): Promise<ConfigResult> {
    // Serialised: each write is based on the version the previous one produced, so quick
    // successive edits are not rejected as stale.
    const run = async (): Promise<ConfigResult> => {
      const r = await this.request({ set_config: { base_config_version: this.config?.config_version ?? 0, patch } });
      if (r.error) {
        if (r.error.code === 409) throw new LeaseError(r.error.message);
        throw new Error(r.error.message || `error ${r.error.code}`);
      }
      const res: ConfigResult = { config_version: r.config_result?.config_version ?? 0, fields: r.config_result?.fields ?? [], session_restarted: !!r.config_result?.session_restarted };
      if (this.config && res.config_version) this.config.config_version = res.config_version;
      return res;
    };
    const p = this.queue.then(run, run);
    this.queue = p.catch(() => undefined);
    return p;
  }

  /** Set one parameter by dotted key ("depth.enabled", "rgb.iso", "session.mode"), like PhoneClient.set(). */
  set(key: string, value: Scalar): Promise<ConfigResult> {
    return this.setConfig(patchFor(key, value, this.spec(key)?.kind));
  }

  /** ParamSpec for a dotted key, from the capabilities. */
  spec(key: string): ParamSpec | undefined {
    const dot = key.indexOf(".");
    const head = key.slice(0, dot), rest = key.slice(dot + 1);
    if (head === "session") return this.capabilities?.session_params.find((p) => p.key === rest);
    return this.capabilities?.streams.find((s) => s.stream_id === head)?.params.find((p) => p.key === rest);
  }

  // ---------------------------------------------------------------- lease
  /** Ask for exclusive config control; true when granted. Released on disconnect. */
  async acquireLease(): Promise<boolean> {
    const r = await this.request({ lease: { action: LEASE.REQUEST, holder: this.clientName } });
    const granted = r.lease?.action === LEASE.GRANTED;
    this.leaseHolder = r.lease?.holder ?? "";
    this.emitLease(granted ? "granted" : "denied");
    return granted;
  }

  async releaseLease(): Promise<void> {
    const r = await this.request({ lease: { action: LEASE.RELEASE, holder: this.clientName } });
    this.leaseHolder = r.lease?.holder ?? "";
    this.emitLease("release");
  }

  // ---------------------------------------------------------------- clock
  /** NTP-style offset estimate; keeps the lowest-RTT sample of `rounds`. */
  async timeSync(rounds = 8): Promise<TimeSync | null> {
    let best: TimeSync | null = null;
    for (let i = 0; i < rounds; i++) {
      const t1 = pcTimeNs();
      let r: any;
      try { r = await this.request({ time_sync_ping: { client_send_ns: t1.toString() } }, 2000); } catch { continue; }
      const t4 = pcTimeNs();
      if (!r.time_sync_pong) continue;
      const t2 = BigInt(r.time_sync_pong.device_recv_ns ?? 0), t3 = BigInt(r.time_sync_pong.device_send_ns ?? 0);
      const rtt = (t4 - t1) - (t3 - t2);
      const offset = ((t2 - t1) + (t3 - t4)) / 2n;   // device - pc
      if (!best || rtt < best.rttNs) best = { offsetNs: -offset, rttNs: rtt };
      await new Promise((res) => setTimeout(res, 50));
    }
    if (best) this.clock = best;
    return best;
  }

  /** Device timestamp -> PC wall clock, nanoseconds (null until a time sync has run). */
  toPcTimeNs(deviceTimeNs: number | bigint): bigint | null {
    return this.clock ? BigInt(deviceTimeNs) + this.clock.offsetNs : null;
  }

  get open(): boolean { return this.control?.readyState === WebSocket.OPEN; }

  close(): void {
    const c = this.control, d = this.data;
    this.control = null; this.data = null;
    if (c) { c.onclose = null; c.close(); }
    if (d) { d.onclose = null; d.close(); }
    this.reset();
  }
}

/** The single length-delimited field of a DataMessage: its still-encoded inner message. */
function innerMessage(bytes: Uint8Array): Uint8Array | null {
  let p = 0;
  const varint = (): number => {
    let v = 0, shift = 0;
    for (;;) { const b = bytes[p++]; v += (b & 0x7f) * 2 ** shift; if (!(b & 0x80)) return v; shift += 7; }
  };
  if (!bytes.length) return null;
  const tag = varint();
  if ((tag & 7) !== 2) return null;
  const len = varint();
  return p + len <= bytes.length ? bytes.subarray(p, p + len) : null;
}
