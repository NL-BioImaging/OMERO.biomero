// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Button, Callout, HTMLTable, Spinner, Tag } from "@blueprintjs/core";
import { fetchWorkflowResources } from "../../apiService";

const SCHEDULER_DEFAULT = "(scheduler default)";

const Resource = ({ resources }) => (
  <span className="inline-flex flex-wrap items-center gap-1">
    <span>{resources.partition || SCHEDULER_DEFAULT}</span>
    {resources.gres && <Tag minimal>gres {resources.gres}</Tag>}
    {resources.gpus && <Tag minimal>gpus {resources.gpus}</Tag>}
  </span>
);

/** The notes of one workflow: what the table alone does not say. */
export const workflowResourceNotes = (workflow, injectGpuFlag) => {
  const notes = [];
  if (workflow.cpu.requestsGpu) {
    notes.push({ intent: "warning", text: "CPU runs also request a GPU" });
  }
  if (!injectGpuFlag) {
    notes.push({
      intent: "none",
      text: "per-run CPU/GPU choice does not change Slurm resources",
    });
  }
  return notes;
};

/**
 * Admin table of the Slurm resources each workflow's CPU and GPU run gets,
 * resolved by BIOMERO from the saved settings; it needs no Slurm connection.
 */
const WorkflowResources = () => {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const mounted = useRef(true);

  useEffect(() => () => { mounted.current = false; }, []);

  const load = useCallback(() => {
    setLoading(true);
    fetchWorkflowResources()
      .then((response) => {
        if (!mounted.current) return;
        setData(response);
        setError(null);
      })
      .catch(() => {
        if (mounted.current) setError("Could not load the workflow resources.");
      })
      .finally(() => {
        if (mounted.current) setLoading(false);
      });
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="my-2">
      <p className="bp5-text-muted">
        What <code>sbatch</code> gets for a CPU and a GPU run of each workflow,
        from the saved settings (save first, then refresh). Resolved from OMERO.web&apos;s
        configuration; a worker with its own environment may differ.
      </p>
      <Button icon="refresh" small onClick={load} loading={loading}>
        Refresh
      </Button>
      {error && (
        <Callout intent="danger" role="alert" className="mt-2">
          {error}
        </Callout>
      )}
      {loading && !data && <Spinner size={20} />}
      {data && data.workflows.length === 0 && (
        <p className="mt-2">No workflows are configured.</p>
      )}
      {data && data.workflows.length > 0 && (
        <div className="overflow-x-auto">
          <HTMLTable compact striped className="mt-2 w-full">
            <thead>
              <tr>
                <th>Workflow</th>
                <th>CPU run</th>
                <th>GPU run</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {data.workflows.map((workflow) => (
                <tr key={workflow.name}>
                  <td>{workflow.name}</td>
                  <td><Resource resources={workflow.cpu} /></td>
                  <td><Resource resources={workflow.gpu} /></td>
                  <td>
                    {workflowResourceNotes(workflow, data.injectGpuFlag).map((note) => (
                      <Tag key={note.text} intent={note.intent} minimal multiline className="mb-1 mr-1">
                        {note.text}
                      </Tag>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </HTMLTable>
        </div>
      )}
    </div>
  );
};

export default WorkflowResources;
