// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useState } from "react";
import { Callout, H6, Spinner } from "@blueprintjs/core";
import { fetchImportHistoryDetail, fetchImportHistoryLog } from "../../apiService";
import FailureSummary from "../../shared/components/FailureSummary";
import LogExcerpt from "../../shared/components/LogExcerpt";
import { objectUrl, startedLabel, workflowSearchUrl } from "../../shared/historyFormat";
import usePolling from "../../shared/usePolling";
import { importFailureHint } from "../importFailureHints";
import { ImportStageTag, isFailedStage, isFinalStage } from "./ImportStageTag";

const ORIGIN_LABELS = { import: "Import tab", upload: "Upload tab", workflow: "Workflow results" };

/** One import order: stage timeline, every file with its link, and what went wrong if it failed. */
export default function ImportDetail({ uuid, isAdmin }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(async signal => {
    try {
      const data = await fetchImportHistoryDetail(uuid, signal);
      if (signal.aborted) return;
      setDetail(data);
      setError("");
    } catch (_) {
      if (!signal.aborted) setError("Could not load this import. Check your connection and OMERO login.");
    }
  }, [uuid]);
  usePolling(load, !(detail && isFinalStage(detail.stage)));
  const loadLog = useCallback(signal => fetchImportHistoryLog(uuid, signal), [uuid]);
  if (error && !detail) return <Callout intent="danger" icon="error">{error}</Callout>;
  if (!detail) return <Spinner size={24} aria-label="Loading import" />;
  const destinationLink = detail.destination && objectUrl(detail.destination.type, detail.destination.id);
  const searchLink = workflowSearchUrl(detail.uuid);
  return (
    <div className="p-4 flex flex-col gap-3">
      {error && <Callout intent="warning" compact role="status">The details could not be refreshed.</Callout>}
      <div className="flex flex-wrap items-center gap-2">
        <ImportStageTag stage={detail.stage} />
        <a href={searchLink} target="_blank" rel="noopener noreferrer" className="font-mono text-xs break-all">{detail.uuid}</a>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm m-0">
        <dt className="bp5-text-muted">Origin</dt><dd className="m-0">{ORIGIN_LABELS[detail.origin] || detail.origin}</dd>
        <dt className="bp5-text-muted whitespace-nowrap">Destination</dt>
        <dd className="m-0">{destinationLink ? <a href={destinationLink} target="_blank" rel="noopener noreferrer">
          {detail.destination_type} {detail.destination_id}</a> : `${detail.destination_type} ${detail.destination_id}`}</dd>
        <dt className="bp5-text-muted whitespace-nowrap">User and group</dt><dd className="m-0">{detail.user_name} in {detail.group_name}</dd>
        {detail.preprocessing && <><dt className="bp5-text-muted">Preprocessing</dt><dd className="m-0 break-all">{detail.preprocessing}</dd></>}
      </dl>
      {isFailedStage(detail.stage) && <FailureSummary hint={importFailureHint(detail.failure_reason)} details={detail.failure || undefined} />}
      <section aria-label="Stages">
        <H6 className="m-0 mb-1">Stages</H6>
        <ol className="list-none p-0 m-0 mt-1 flex flex-col gap-1">
          {detail.stages.map((step, index) => <li key={`${step.stage}-${index}`} className="flex items-center gap-2 text-sm">
            <ImportStageTag stage={step.stage} minimal /><span className="bp5-text-muted">{startedLabel(step.timestamp)}</span>
          </li>)}
        </ol>
      </section>
      <section aria-label="Files">
        <H6 className="m-0 mb-1">Files ({detail.file_count})</H6>
        <ul className="list-none p-0 m-0 mt-1 max-h-96 overflow-auto">
          {detail.files.map((file, index) => {
            const link = file.target ? objectUrl(file.target.type, file.target.id) : null;
            return <li key={`${file.name}-${index}`} className="truncate text-sm">
              <a href={link || searchLink} target="_blank" rel="noopener noreferrer"
                title={link ? `Open ${file.target.type} ${file.target.id}` : "Search OMERO for this import"}>{file.name}</a>
            </li>;
          })}
        </ul>
        {detail.file_count > detail.files.length && <p className="text-xs bp5-text-muted">
          and {detail.file_count - detail.files.length} more files.</p>}
      </section>
      {isAdmin && <LogExcerpt load={loadLog} title="Importer log" />}
    </div>
  );
}
