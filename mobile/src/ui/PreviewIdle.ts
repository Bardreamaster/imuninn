import { useCallback, useEffect, useRef, useState } from "react";
import { AppState } from "react-native";

import { MuninnCore } from "../../modules/muninn-core/src";
import { onReportedActivity } from "./BlackScreen";

/** How long the camera may run for the preview alone while nobody touches the phone. */
const PREVIEW_IDLE_MS = 120_000;

/** Preview idle pause. Without a capture session the preview is the only reason the
 *  camera (and in AR mode the tracking) runs, and that alone keeps the phone warm. After
 *  `PREVIEW_IDLE_MS` without a touch the preview is paused and the camera stops; any touch
 *  brings it back, and so does the start of a capture session (from the phone or a PC).
 *
 *  `watching`: the preview is on and nothing is being captured. `paused` is only ever true
 *  while watching. `activity` is for touch handlers the native signal does not cover. */
export function usePreviewIdle(watching: boolean) {
  const [paused, setPaused] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const watchingRef = useRef(watching);
  watchingRef.current = watching;

  const clear = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };

  const activity = useCallback(() => {
    clear();
    setPaused(false);
    if (watchingRef.current) timer.current = setTimeout(() => setPaused(true), PREVIEW_IDLE_MS);
  }, []);

  // The same signals as the black-screen timer: every touch in any window, typing, and
  // touches inside our own modals. Coming back to the app counts as well.
  useEffect(() => {
    const sub = MuninnCore.addListener("onUserActivity", activity);
    const off = onReportedActivity(activity);
    const app = AppState.addEventListener("change", (s) => { if (s === "active") activity(); });
    return () => { sub.remove(); off(); app.remove(); clear(); };
  }, [activity]);

  // A capture starting or stopping, or the preview button, restarts the countdown.
  useEffect(() => { activity(); }, [watching, activity]);

  return { paused: paused && watching, activity };
}
