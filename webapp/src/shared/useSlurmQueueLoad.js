// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { useEffect, useState } from "react";
import { fetchSlurmQueueLoad } from "../apiService";

// The server reads the queue at most once a minute; polling faster only
// returns the same answer.
export const QUEUE_LOAD_REFRESH_MS = 60 * 1000;
export const QUEUE_LOAD_ERROR = "Could not refresh the Slurm queue load.";

/**
 * How busy the Slurm CPU and GPU queues are, refreshed while the page is
 * visible. Stops polling when the administrator has not enabled it.
 *
 * @returns {{queueLoad: ?Object, error: string}} The last response of
 *   GET api/analyzer/slurm/queue/ (kept when a refresh fails) and the error
 *   of the last refresh, if any.
 */
export default function useSlurmQueueLoad() {
  const [queueLoad, setQueueLoad] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    let refreshing = false;
    let enabled = true;
    const visible = () => document.visibilityState !== "hidden";
    const refresh = async () => {
      if (refreshing || !enabled || !visible() || controller.signal.aborted) return;
      refreshing = true;
      clearTimeout(timer);
      try {
        const data = await fetchSlurmQueueLoad(controller.signal);
        if (!controller.signal.aborted) {
          enabled = data?.enabled === true;
          setQueueLoad(data);
          setError("");
        }
      } catch (_) {
        if (!controller.signal.aborted) setError(QUEUE_LOAD_ERROR);
      } finally {
        refreshing = false;
        if (!controller.signal.aborted && enabled && visible()) {
          timer = setTimeout(refresh, QUEUE_LOAD_REFRESH_MS);
        }
      }
    };
    const onVisibility = () => {
      clearTimeout(timer);
      if (visible()) void refresh();
    };
    void refresh();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);
  return { queueLoad, error };
}
