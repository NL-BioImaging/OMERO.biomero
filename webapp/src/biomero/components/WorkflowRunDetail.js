// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useRef, useState } from "react";
import { Button, Callout, H6, HTMLTable, Icon, Spinner, Tag } from "@blueprintjs/core";
import { fetchWorkflowHistoryDetail, fetchWorkflowHistoryLog } from "../../apiService";
import FailureSummary from "../../shared/components/FailureSummary";
import LogExcerpt from "../../shared/components/LogExcerpt";
import { durationLabel, originalFileUrl, startedLabel, workflowSearchUrl } from "../../shared/historyFormat";
import usePolling, { useNow } from "../../shared/usePolling";
import AbortRunButton from "./AbortRunButton";
import { GPU_INPUT_ID } from "./ComputeResourceChoice";
import { RunDataTabs, statusIntent } from "./PreviousRuns";
import { workflowFailureHint } from "../workflowFailureHints";
import { PHASE_LABELS } from "../workflowPhases";

export const FINAL_STATUSES = ["DONE", "FAILED", "CANCELLED"];

/** The phases of a run as a step indicator: finished, current, failed and still to come. */
function PhaseStepper({ detail }) {
  const reached = detail.phases.indexOf(detail.status === "DONE" ? "DONE" : detail.phase || detail.failed_phase);
  const stopped = detail.status === "CANCELLED";
  return <ol aria-label="Progress" className="list-none p-0 m-0 flex flex-wrap items-center gap-2">
    {detail.phases.map((phase, index) => {
      const failed = ["FAILED", "CANCELLED"].includes(detail.status) && index === reached;
      const done = index < reached || detail.status === "DONE";
      const current = !failed && !done && index === reached;
      return <li key={phase} aria-current={current ? "step" : undefined}>
        <Tag round minimal={!current && !failed} intent={failed ? (stopped ? "warning" : "danger") : current ? "primary" : done ? "success" : "none"}
          icon={failed ? (stopped ? "ban-circle" : "error") : current ? "refresh" : done ? "tick" : "circle"}>{PHASE_LABELS[phase] || phase}</Tag>
      </li>;
    })}
  </ol>;
}

function StepsTable({ steps }) {
  return <div className="overflow-x-auto"><HTMLTable compact striped className="w-full text-xs">
    <thead><tr><th>Step</th><th>Status</th><th>Started</th><th>Duration</th><th>Slurm job</th></tr></thead>
    <tbody>{steps.map(step => <tr key={step.task_id}>
      <td className="whitespace-nowrap">{step.name} {step.version}</td>
      <td><Tag minimal intent={statusIntent(step.status)}>{step.status}</Tag></td>
      <td className="whitespace-nowrap">{step.started ? startedLabel(step.started) : "-"}</td>
      <td className="whitespace-nowrap">{durationLabel(step.started, step.ended) || "-"}</td>
      <td className="whitespace-nowrap">{step.jobs.length ? step.jobs.map(job => <div key={job.slurm_job_id}>
        <span className="font-mono">{job.slurm_job_id}</span>{" "}
        {job.state ? <Tag minimal round intent={statusIntent(job.state)}>{job.state}</Tag> : "-"}{job.progress ? ` ${job.progress}` : ""}</div>) : "-"}</td>
    </tr>)}</tbody>
  </HTMLTable></div>;
}

// biomero-scripts records these plain sentences in the error of a cancelled run: a Slurm job that ended before the
// cancel, and an abort during the import of the results. The rest of that error (the cancel text, job lists,
// internals) is not for members: show only these exact sentences.
const OUTCOME_NOTES = [
  /Slurm job \d+ had already ended \([A-Z_]+\); its results were not imported\./g,
  /The import of the results was stopped; results already imported or queued for import stay in OMERO\./g,
];
// A presentation filter, not a trust boundary: the member-typed cancel reason is part of the same error text.
const outcomeNotes = error => [...new Set(typeof error === "string" ? OUTCOME_NOTES.flatMap(re => error.match(re) || []) : [])];

/** One run: phase stepper, steps with their Slurm jobs, results and, when it failed, what to do. */
export default function WorkflowRunDetail({ id, isAdmin, onReuse, onCancelAnswered }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const full = useRef(false);
  const load = useCallback(async signal => {
    try {
      // The first answer is complete. While the run runs only its status and steps are refreshed;
      // a run that just finished is read completely once more, for its results.
      const light = full.current;
      let data = await fetchWorkflowHistoryDetail(id, signal, light);
      if (signal.aborted) return;
      if (light && FINAL_STATUSES.includes(data.status)) data = await fetchWorkflowHistoryDetail(id, signal);
      if (signal.aborted) return;
      if (light && data.logs === undefined) setDetail(previous => ({ ...previous, ...data }));
      else setDetail(data);
      full.current = true;
      setError("");
    } catch (_) {
      if (!signal.aborted) setError("Could not load this run. Check your connection and OMERO login.");
    }
  }, [id]);
  const loadLog = useCallback(signal => fetchWorkflowHistoryLog(id, signal), [id]);
  const running = !(detail && FINAL_STATUSES.includes(detail.status));
  const reload = usePolling(load, running);
  // Read the whole run once more: who asked to cancel and why only come with a complete answer.
  const cancelAnswered = outcome => { full.current = false; reload(); onCancelAnswered?.(outcome); };
  const now = useNow(running);
  if (error && !detail) return <Callout intent="danger" icon="error">{error}</Callout>;
  if (!detail) return <Spinner size={24} aria-label="Loading run" />;
  const failedDetails = [detail.error, ...detail.steps.filter(step => step.error).map(step => `${step.name}: ${step.error}`)]
    .filter(Boolean).join("\n");
  const usesGpu = detail.form[GPU_INPUT_ID];
  // A cancel is a request: the status view shows it when the run writes next, the run itself knows at once.
  const status = detail.cancel_requested && !FINAL_STATUSES.includes(detail.status) ? "CANCELLING" : detail.status;
  return (
    <div className="p-4 flex flex-col gap-3">
      {error && <Callout intent="warning" compact role="status">The details could not be refreshed.</Callout>}
      <div className="flex flex-wrap items-center gap-2">
        <Tag intent={statusIntent(status)}>{status}</Tag>
        <strong>{detail.workflow_name}</strong><span className="bp5-text-muted">{detail.form.version}</span>
        <a href={workflowSearchUrl(detail.workflow_id)} target="_blank" rel="noopener noreferrer"
          className="font-mono text-xs break-all">{detail.workflow_id}</a>
      </div>
      <div className="text-sm bp5-text-muted">
        Started {startedLabel(detail.started)} · {durationLabel(detail.started, detail.ended || now) || "duration unavailable"}
        {usesGpu !== undefined && ` · ${usesGpu ? "GPU" : "CPU"}`}
      </div>
      <PhaseStepper detail={detail} />
      {["CANCELLING", "CANCELLED"].includes(status) && <Callout compact intent="warning" icon="ban-circle" role="status">
        {status === "CANCELLING"
          ? "A cancel was requested. The run stops at its next step and its Slurm jobs are cancelled."
          : "This run was cancelled."}
        {detail.cancel_requested_by_name && ` Requested by ${detail.cancel_requested_by_name}.`}
        {detail.cancel_reason && ` Reason: ${detail.cancel_reason}`}
        {status === "CANCELLED" && outcomeNotes(detail.error).map(note => <div key={note} className="mt-1">{note}</div>)}
      </Callout>}
      {detail.status === "FAILED" && <FailureSummary hint={workflowFailureHint(detail.failed_phase, detail.logs.length > 0, failedDetails)} details={failedDetails}>
        <Button intent="primary" icon="repeat" disabled={!!detail.rerun_error} onClick={() => onReuse(detail.workflow_id)}>Reuse settings</Button>
      </FailureSummary>}
      <section aria-label="Steps"><H6 className="m-0 mb-1">Steps</H6>
        {detail.steps.length ? <StepsTable steps={detail.steps} /> : <p className="text-xs bp5-text-muted">No steps recorded yet.</p>}
      </section>
      {(detail.logs.length > 0 || detail.script_output?.length > 0) && <section aria-label="Logs"><H6 className="m-0 mb-1">Logs</H6>
        <ul className="list-none p-0 m-0 text-sm">
          {detail.logs.map(log => <li key={log.file_id}>
            <a href={originalFileUrl(log.file_id)} target="_blank" rel="noopener noreferrer"><Icon icon="document" size={12} /> {log.name}</a>
            <span className="bp5-text-muted"> Slurm job log</span>
          </li>)}
          {(detail.script_output || []).map(file => <li key={file.file_id}>
            <a href={originalFileUrl(file.file_id)} target="_blank" rel="noopener noreferrer"><Icon icon="document" size={12} /> {file.name}</a>
            <span className="bp5-text-muted"> output of the script that started the run</span>
          </li>)}
        </ul>
      </section>}
      {isAdmin && <LogExcerpt load={loadLog} title="Worker log" />}
      {(detail.form.IDs.length > 0 || detail.outputs?.length > 0) && <RunDataTabs detail={detail} />}
      <div className="flex flex-wrap gap-2">
        {detail.status === "DONE" && <Button icon="search" onClick={() => window.open(workflowSearchUrl(detail.workflow_id), "_blank", "noopener")}>
          Find results in OMERO</Button>}
        <AbortRunButton offered={Boolean(detail.can_cancel)} id={detail.workflow_id} label={detail.workflow_id.slice(0, 8)} onAnswered={cancelAnswered} />}
        {detail.status !== "FAILED" && <Button icon="repeat" disabled={!!detail.rerun_error} onClick={() => onReuse(detail.workflow_id)}>Reuse settings</Button>}
      </div>
    </div>
  );
}
