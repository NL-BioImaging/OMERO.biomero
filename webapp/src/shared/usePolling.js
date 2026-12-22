// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { useEffect, useState } from "react";

export const POLL_INTERVAL_MS = 20 * 1000;

/**
 * Run `load(signal)` while `active`: at once (so a tab refreshes when it opens),
 * then again `intervalMs` after the previous call settled. Polling pauses while
 * the document is hidden and refreshes when it is visible again; `load` handles
 * its own errors. Changing `load` restarts the loop, and unmounting aborts it.
 *
 * @returns {Function} reload - restarts the loop immediately
 */
export default function usePolling(load, active = true, intervalMs = POLL_INTERVAL_MS) {
  const [restarts, setRestarts] = useState(0);
  useEffect(() => {
    if (!active) return undefined;
    const controller = new AbortController();
    let timer;
    let running = false;
    const visible = () => document.visibilityState !== "hidden";
    const tick = async () => {
      clearTimeout(timer);
      if (running || controller.signal.aborted || !visible()) return;
      running = true;
      try {
        await load(controller.signal);
      } catch (_) {
        // The loader keeps its rows and reports the failure itself.
      }
      running = false;
      if (!controller.signal.aborted && visible()) timer = setTimeout(tick, intervalMs);
    };
    document.addEventListener("visibilitychange", tick);
    void tick();
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [load, active, intervalMs, restarts]);
  return () => setRestarts(value => value + 1);
}

/** The current time, re-read every `intervalMs` while `active`, for live elapsed times. */
export function useNow(active = true, intervalMs = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [active, intervalMs]);
  return now;
}
