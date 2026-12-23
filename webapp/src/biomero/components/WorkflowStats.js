// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useState } from "react";
import { Button, Callout, Collapse, H6, Spinner } from "@blueprintjs/core";
import { fetchWorkflowStats } from "../../apiService";
import { freshParams } from "../../shared/components/HistoryFilters";
import usePolling from "../../shared/usePolling";

/** "6 s", "1m 03s" or "1h 05m": the task durations are mostly seconds, so seconds are shown. */
export const averageLabel = value => {
  if (value == null) return "-";
  const seconds = Math.round(value);
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${String(seconds % 60).padStart(2, "0")}s`;
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
};

// Bars are plain divs: three small statistics do not justify a chart library.
function BarRows({ title, rows, label, value, valueLabel = row => String(value(row)) }) {
  const largest = Math.max(1, ...rows.map(value));
  return <section aria-label={title} className="min-w-0">
    <H6 className="m-0">{title}</H6>
    {rows.length === 0 && <p className="bp5-text-muted text-xs">No data in this period.</p>}
    <ul className="list-none p-0 m-0 mt-1 flex flex-col gap-1">
      {rows.map(row => <li key={label(row)} className="text-xs">
        <div className="flex justify-between gap-2"><span className="truncate" title={label(row)}>{label(row)}</span><span>{valueLabel(row)}</span></div>
        <div className="h-2 bg-gray-200 rounded"><div className="h-2 bg-blue-500 rounded" style={{ width: `${(100 * value(row)) / largest}%` }} /></div>
      </li>)}
    </ul>
  </section>;
}

/** Collapsible statistics above the run table, for the active filters. */
export default function WorkflowStats({ params, active }) {
  const [open, setOpen] = useState(false);
  const [stats, setStats] = useState(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(async signal => {
    try {
      const data = await fetchWorkflowStats(freshParams(params), signal);
      if (signal.aborted) return;
      setStats(data);
      setFailed(false);
    } catch (_) {
      if (!signal.aborted) setFailed(true);
    }
  }, [params]);
  usePolling(load, active && open);
  return <div className="mb-3">
    <Button minimal icon={open ? "chevron-down" : "chevron-right"} aria-expanded={open} onClick={() => setOpen(value => !value)}>
      Statistics
    </Button>
    <Collapse isOpen={open}>
      {failed && <Callout intent="warning" compact role="status">Statistics could not be loaded.</Callout>}
      {!stats && !failed && <Spinner size={20} aria-label="Loading statistics" />}
      {stats && <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 p-2">
        <BarRows title="Task runs per workflow and version" rows={stats.by_workflow} value={row => row.runs}
          label={row => `${row.name} ${row.version || ""}`.trim()} />
        <BarRows title="Average task duration" rows={stats.by_workflow.filter(row => row.average_seconds != null)}
          value={row => row.average_seconds} label={row => `${row.name} ${row.version || ""}`.trim()}
          valueLabel={row => averageLabel(row.average_seconds)} />
        <BarRows title="Runs per day (UTC)" rows={stats.per_day} value={row => row.runs} label={row => row.day} />
        <BarRows title="Slurm jobs by state (all tasks)" rows={stats.jobs_by_state} value={row => row.jobs} label={row => row.state || "unknown"} />
      </div>}
    </Collapse>
  </div>;
}
