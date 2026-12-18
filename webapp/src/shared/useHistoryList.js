// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { useCallback, useState } from "react";
import { freshParams } from "./components/HistoryFilters";
import usePolling from "./usePolling";

/**
 * One page of a server-side history list, refreshed by polling.
 *
 * A failed refresh keeps the rows already shown (`stale`); only a failure
 * before any page arrived is an `error` the page must show on its own.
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
  const load = useCallback(async signal => {
    try {
      const data = await fetchPage(freshParams(JSON.parse(paramsKey)), signal);
      if (signal.aborted) return;
      setPage({ key: paramsKey, data });
      setError("");
    } catch (_) {
      if (!signal.aborted) setError("Could not load the list. Check your connection and OMERO login.");
    }
  }, [fetchPage, paramsKey]);
  const reload = usePolling(load, active);
  return {
    data: page?.data ?? null,
    loading: active && !error && page?.key !== paramsKey,
    error: page ? "" : error,
    stale: Boolean(page && error),
    reload,
  };
}
