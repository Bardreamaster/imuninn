import { useCallback, useEffect, useRef, useState } from "react";
import { AppState, Platform, Pressable, Text, View } from "react-native";

import { MuninnCore } from "../../modules/muninn-core/src";
import { t } from "./i18n";

const IDLE_MS = 5000;

/** Black-screen mode: after `IDLE_MS` without touches the whole UI is covered by a
 *  pure-black layer and the backlight goes to minimum (near zero power on OLED).
 *  Capture and streaming keep running; the idle timer stays disabled so iOS never
 *  locks. A tap wakes the screen; every touch or text edit (reported natively by
 *  `onUserActivity`, plus the JS onTouchStart fallback) restarts the IDLE_MS countdown.
 *
 *  `enabled` is the session parameter `session.black_screen` from the config store, so
 *  the phone button and a remote `dev.set("session.black_screen", True)` are one switch;
 *  `setEnabled` writes it back through the normal config patch path.
 *
 *  While the app is not in front (iOS: inactive, e.g. Control Center or Notification
 *  Center pulled down; Android: window focus lost to the notification shade; either:
 *  background) the countdown is cancelled and a dark screen is woken, so the system
 *  panel is never covered at brightness 0. Back in front the full IDLE_MS restarts.
 *  `modalOpen`: one of our own Modals is up. On Android it is a Dialog window that also
 *  takes focus from the activity, which must not count as leaving the app. */
const activityListeners = new Set<() => void>();

/** "The user touched something": for views the main view's onTouchStart does not cover.
 *  A Modal is its own window on Android, so the native touch watcher (which sits on the
 *  activity's window) never sees touches inside one; the modals call this instead. */
export function reportActivity(): void {
  activityListeners.forEach((f) => f());
}

/** Hears `reportActivity` calls; returns the function that stops listening. */
export function onReportedActivity(f: () => void): () => void {
  activityListeners.add(f);
  return () => { activityListeners.delete(f); };
}

export function useBlackScreen(enabled: boolean, setEnabled: (v: boolean) => void, modalOpen = false) {
  const [dimmed, setDimmed] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const savedBrightness = useRef<number | null>(null);
  const inFront = useRef(true);
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const modalOpenRef = useRef(modalOpen);
  modalOpenRef.current = modalOpen;

  const clear = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };

  const dim = useCallback(() => {
    if (savedBrightness.current === null) savedBrightness.current = MuninnCore.uiInfo().brightness;
    MuninnCore.setScreenBrightness(0);
    setDimmed(true);
  }, []);

  const wake = useCallback(() => {
    if (savedBrightness.current !== null) {
      MuninnCore.setScreenBrightness(savedBrightness.current);
      savedBrightness.current = null;
    }
    setDimmed(false);
  }, []);

  const arm = useCallback(() => {
    clear();
    if (inFront.current) timer.current = setTimeout(dim, IDLE_MS);
  }, [dim]);

  /** Any touch while enabled: wake (if dark) and re-arm the idle timer. */
  const touch = useCallback(() => {
    if (!enabled) return;
    if (dimmed) wake();
    arm();
  }, [enabled, dimmed, wake, arm]);

  const toggle = useCallback(() => setEnabled(!enabled), [enabled, setEnabled]);

  // Native activity signal: any touch in any window (modals, sliders held down, drags)
  // and keyboard typing re-arm the idle timer, so the screen only goes dark after
  // IDLE_MS of real inactivity. The ref keeps one subscription for the hook's lifetime.
  const touchRef = useRef(touch);
  touchRef.current = touch;
  useEffect(() => {
    const sub = MuninnCore.addListener("onUserActivity", () => touchRef.current());
    const local = () => touchRef.current();
    activityListeners.add(local);
    return () => { sub.remove(); activityListeners.delete(local); };
  }, []);

  // System panel / background: no countdown and no dark screen while the app is not in
  // front; coming back restarts the full countdown.
  useEffect(() => {
    const leave = () => { inFront.current = false; clear(); wake(); };
    const back = () => {
      if (inFront.current) return;
      inFront.current = true;
      if (enabledRef.current) arm();
    };
    const subs = [AppState.addEventListener("change", (s) => (s === "active" ? back() : leave()))];
    if (Platform.OS === "android") {
      subs.push(AppState.addEventListener("blur", () => { if (!modalOpenRef.current) leave(); }));
      subs.push(AppState.addEventListener("focus", back));
    }
    return () => subs.forEach((s) => s.remove());
  }, [arm, wake]);

  // Follow the switch wherever it was flipped (button, remote client, profile).
  useEffect(() => {
    if (enabled) arm();
    else { clear(); wake(); }
  }, [enabled, arm, wake]);

  useEffect(() => () => { clear(); if (savedBrightness.current !== null) MuninnCore.setScreenBrightness(savedBrightness.current); }, []);

  return { enabled, dimmed, toggle, touch };
}

export function BlackOverlay({ visible, onTap }: { visible: boolean; onTap: () => void }) {
  if (!visible) return null;
  return (
    <Pressable onPress={onTap} style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0, backgroundColor: "#000", zIndex: 1000 }}>
      <View style={{ flex: 1, alignItems: "center", justifyContent: "flex-end", paddingBottom: 40 }}>
        <Text style={{ color: "#222", fontSize: 12 }}>{t("dim.tap")}</Text>
      </View>
    </Pressable>
  );
}
