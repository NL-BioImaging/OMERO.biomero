// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { useCallback, useRef, useState } from "react";
import { freshParams } from "./components/HistoryFilters";
import usePolling from "./usePolling";

/**
 * One page of a server-side history list, refreshed by polling.
 *
 * A failed background refresh keeps the rows already shown (`stale`); a failure for a new
 * query (or before any page arrived) is an `error` the page shows on its own, without old rows.
 *
 * @param {Function} fetchPage - (params, signal) => Promise of the response
 * @param {object} params - the query, as the API expects it; send a new object per query
 * @param {boolean} active - whether the owning tab is open
 * @returns {{data: ?object, loading: boolean, error: string, stale: boolean, reload: Function}}
 */
export default function useHistoryList(fetchPage, params, active) {
  const [page, setPage] = useState(null);
  const [error, setError] = useState("");
  const paramsKey = JSON.stringify(params);
  const shownKey = useRef(null);
  const load = useCallback(async signal => {
    // A new query starts without the previous query's error.
    if (shownKey.current !== paramsKey) setError("");
    try {
      const data = await fetchPage(freshParams(JSON.parse(paramsKey)), signal);
      if (signal.aborted) return;
      shownKey.current = paramsKey;
      setPage({ key: paramsKey, data });
      setError("");
    } catch (_) {
      if (!signal.aborted) setError("Could not load the list. Check your connection and OMERO login.");
    }
  }, [fetchPage, paramsKey]);
  const reload = usePolling(load, active);
  // Rows of an earlier query are kept for a background refresh only: when the request for a
  // changed query fails, the page shows the error, not rows that do not match the filters.
  const current = page?.key === paramsKey;
  return {
    data: page && (current || !error) ? page.data : null,
    loading: active && !error && !current,
    error: !page || !current ? error : "",
    stale: Boolean(current && error),
    reload,
  };
}
