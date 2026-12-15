// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { Intent, Tag, Tooltip } from "@blueprintjs/core";
import useSlurmQueueLoad from "../useSlurmQueueLoad";

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

// The server sends an ISO timestamp; show it as local time, or as sent if the
// browser cannot parse it.
const formatCheckedAt = (checkedAt) => {
  const date = new Date(checkedAt);
  return Number.isNaN(date.getTime()) ? String(checkedAt) : date.toLocaleTimeString();
};

/**
 * Summarise one partition's load (a PartitionLoad from BIOMERO core).
 *
 * @param {string} label Resource name shown to the user, such as "GPU".
 * @param {Object} load The partition load.
 * @param {"cpus"|"nodes"} unit What counts as free: CPUs suit CPU jobs, whole
 *   nodes suit GPU jobs, which usually need a node's GPU.
 * @returns {{text: string, details: string, intent: string}}
 */
export const describeQueueLoad = (label, load, unit) => {
  const free = unit === "cpus" ? load.cpus_idle : load.nodes_idle;
  const total = unit === "cpus" ? load.cpus_total : load.nodes_total;
  const waiting = load.pending_jobs > 0 ? ` · ${load.pending_jobs} waiting` : "";
  const details =
    `Partition ${load.partition}: ${load.nodes_idle} of ${plural(load.nodes_total, "node")} ` +
    `and ${load.cpus_idle} of ${plural(load.cpus_total, "CPU")} idle; ` +
    `${plural(load.pending_jobs, "job")} of all users waiting. Partly used nodes count as busy.`;
  if (!load.available) {
    return { text: `${label} unavailable`, details, intent: Intent.DANGER };
  }
  const busy = free === 0 || load.pending_jobs > 0;
  return {
    text: `${label} ${free}/${total} ${unit === "cpus" ? "CPUs" : "nodes"} free${waiting}`,
    details,
    intent: busy ? Intent.WARNING : Intent.SUCCESS,
  };
};

/** Compact tag for one partition's load; reusable next to a CPU/GPU choice. */
export const QueueLoadTag = ({ label, load, unit, note = "" }) => {
  const { text, details, intent } = describeQueueLoad(label, load, unit);
  return (
    <Tooltip content={note ? `${details} ${note}` : details} position="bottom">
      <Tag minimal intent={intent} icon={intent === Intent.SUCCESS ? "tick" : "time"}>
        {text}
      </Tag>
    </Tooltip>
  );
};

/** How busy the CPU and GPU queues are, next to the Slurm status. */
const SlurmQueueIndicator = () => {
  const { queueLoad, error } = useSlurmQueueLoad();
  if (!queueLoad?.enabled || queueLoad.checking) return null;
  if (!queueLoad.available) {
    return (
      <Tooltip content={queueLoad.reason || "The Slurm queue could not be read."} position="bottom">
        <Tag minimal icon="help">Queue load unknown</Tag>
      </Tooltip>
    );
  }
  const note = error ? `${error} Showing the load of ${formatCheckedAt(queueLoad.checked_at)}.` : "";
  return (
    <div className="flex items-center space-x-2" role="group" aria-label="Slurm queue load">
      {queueLoad.cpu && <QueueLoadTag label="CPU" load={queueLoad.cpu} unit="cpus" note={note} />}
      {queueLoad.gpu && <QueueLoadTag label="GPU" load={queueLoad.gpu} unit="nodes" note={note} />}
    </div>
  );
};

export default SlurmQueueIndicator;
