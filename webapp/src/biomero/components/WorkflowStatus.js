// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useMemo, useState } from "react";
import { Button, Drawer, H4, ProgressBar, Tab, Tabs, Tag } from "@blueprintjs/core";
import { fetchWorkflowHistory } from "../../apiService";
import HistoryFilters, { defaultFilters, filtersToParams } from "../../shared/components/HistoryFilters";
import HistoryList from "../../shared/components/HistoryList";
import { startedLabel, workflowSearchUrl } from "../../shared/historyFormat";
import useHistoryList from "../../shared/useHistoryList";
import LiveElapsed from "../../shared/components/LiveElapsed";
import { currentTaskLabel } from "../workflowPhases";
import { statusIntent } from "./PreviousRuns";
import AbortRunButton from "./AbortRunButton";
import WorkflowJobs from "./WorkflowJobs";
import WorkflowRunDetail, { FINAL_STATUSES } from "./WorkflowRunDetail";
import WorkflowStats from "./WorkflowStats";

// OMERO's own top bar is 35 px high; the drawer starts below it.
const DRAWER_STYLE = { top: 35 };
const STATUS_OPTIONS = [{ value: "all", label: "All statuses" }, { value: "active", label: "Running" },
  { value: "done", label: "Done" }, { value: "failed", label: "Failed" }, { value: "cancelled", label: "Cancelled" }];
const ROW_TINTS = { DONE: "bg-green-50", FAILED: "bg-red-50", CANCELLED: "bg-yellow-50" };
const STATUS_ICONS = { DONE: "tick-circle", FAILED: "error", CANCELLING: "stop", CANCELLED: "ban-circle" };
const column = (key, label, width, minWidth = 80, help) => ({ key, label, width, minWidth, help });

// The stored progress text ("100%", "100") is shown as it is; only the bar parses it.
const progressFraction = text => {
  const value = Number.parseFloat(text);
  return Number.isFinite(value) ? Math.min(1, Math.max(0, value / 100)) : null;
};

/** Analyze > Status: the user's workflow runs and Slurm jobs, refreshed while the tab is open. */
export default function WorkflowStatus({ active, isAdmin, onReuse }) {
  const [filters, setFilters] = useState(defaultFilters);
  const [openId, setOpenId] = useState(null);
  const [view, setView] = useState("runs");
  // Runs whose cancel this page requested: the status view shows the request only when the run writes next.
  const [requested, setRequested] = useState(() => new Set());
  const changeFilters = useCallback(patch => setFilters(previous => ({ ...previous, offset: 0, ...patch })), []);
  const params = useMemo(() => filtersToParams(filters), [filters]);
  const fetchRuns = useCallback((query, signal) => fetchWorkflowHistory(query.q, query.offset, signal, query), []);
  const list = useHistoryList(fetchRuns, params, active && view === "runs");
  const statsParams = useMemo(() => ({ ...params, offset: undefined, status: undefined }), [params]);
  const showUsers = filters.allUsers;
  const showGroup = filters.allGroups || filters.allUsers;
  const columns = useMemo(() => [
    column("status", "Status", 130, 100), column("id", "Workflow ID", 110, 80, "Identifies this run. Click it to search OMERO for its results."),
    column("workflow", "Workflow", 170, 100), column("progress", "Progress", 170, 100), column("task", "Current task", 160),
    column("started", "Started", 160, 110), column("elapsed", "Elapsed", 90),
    ...(showUsers ? [column("user", "User", 110)] : []), ...(showGroup ? [column("group", "Group", 110)] : []),
    column("actions", "", 200, 80),
  ], [showUsers, showGroup]);

  const answered = useCallback((id, outcome) => {
    if (outcome !== "finished") setRequested(previous => new Set(previous).add(id));
    list.reload();
  }, [list]);

  const renderRow = listed => {
    const final = FINAL_STATUSES.includes(listed.status);
    const cancelling = !final && requested.has(listed.workflow_id);
    const run = cancelling ? { ...listed, status: "CANCELLING" } : listed;
    const fraction = progressFraction(run.progress);
    return <tr key={run.workflow_id} className={ROW_TINTS[run.status] || ""}>
      <td><Tag intent={statusIntent(run.status)} icon={STATUS_ICONS[run.status] || "refresh"}>{run.status}</Tag></td>
      <td><a href={workflowSearchUrl(run.workflow_id)} target="_blank" rel="noopener noreferrer" className="font-mono text-xs"
        title={run.workflow_id}>{run.workflow_id.slice(0, 8)}</a></td>
      <td className="truncate" title={run.workflow_name}>{run.workflow_name}</td>
      <td>{fraction !== null && <ProgressBar value={fraction} stripes={false} animate={false}
        intent={{ FAILED: "danger", DONE: "success", CANCELLING: "warning", CANCELLED: "warning" }[run.status] || "primary"} />}
        <span className="text-xs">{run.progress}</span></td>
      <td className="truncate" title={currentTaskLabel(run)}>{currentTaskLabel(run)}</td>
      <td>{startedLabel(run.started)}</td>
      <td>{final ? "-" : <LiveElapsed started={run.started} active={active} />}</td>
      {showUsers && <td className="truncate">{run.user_name}</td>}
      {showGroup && <td className="truncate">{run.group_name}</td>}
      <td><div className="flex flex-wrap gap-1">
        <Button small minimal icon="list-detail-view" onClick={() => setOpenId(run.workflow_id)}
          aria-label={`${run.status === "DONE" ? "Results" : "Details"} of run ${run.workflow_id.slice(0, 8)}`}>
          {run.status === "DONE" ? "Results" : "Details"}</Button>
        <AbortRunButton small minimal offered={Boolean(run.can_cancel) && !cancelling} id={run.workflow_id} label={run.workflow_id.slice(0, 8)}
          onAnswered={outcome => answered(run.workflow_id, outcome)} />}
      </div></td>
    </tr>;
  };

  return (
    <div className="max-h-[calc(100vh-225px)] overflow-y-auto">
      <H4>Status</H4>
      <div className="bp5-form-group">
        <div className="bp5-form-content">
          <div className="bp5-form-helper-text">
            Follow your workflow runs while they work, or browse earlier ones. Open a run to see its steps and Slurm jobs,
            to find its results, or to reuse its settings.
          </div>
        </div>
      </div>
      <div className="p-4">
        <Tabs id="status-views" selectedTabId={view} onChange={setView}>
          <Tab id="runs" title={<span className="text-base">Runs</span>} />
          <Tab id="jobs" title={<span className="text-base">Slurm jobs</span>} />
        </Tabs>
        {view === "runs" ? <>
          <HistoryFilters filters={filters} onChange={changeFilters} isAdmin={isAdmin} statusOptions={STATUS_OPTIONS}
            searchLabel="Search name or ID" />
          <WorkflowStats params={statsParams} active={active} />
          <HistoryList list={list} itemsKey="runs" columns={columns} storageKey="workflow-status" renderRow={renderRow}
            emptyText="No runs match these filters. Try a wider date range." onPage={changeFilters} />
        </> : <WorkflowJobs active={active} isAdmin={isAdmin} />}
      </div>
      <Drawer isOpen={Boolean(openId)} onClose={() => setOpenId(null)} title="Run details" size="min(760px, 95%)" style={DRAWER_STYLE}>
        {openId && <WorkflowRunDetail key={openId} id={openId} isAdmin={isAdmin} onReuse={id => { setOpenId(null); onReuse(id); }}
          onCancelAnswered={outcome => answered(openId, outcome)} onOpenRun={setOpenId} />}
      </Drawer>
    </div>
  );
}
