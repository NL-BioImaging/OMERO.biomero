// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { Intent, Tag, Tooltip } from "@blueprintjs/core";

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const waitingText = (pending) => (pending > 0 ? ` · ${pending} waiting` : "");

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
  const details =
    `Partition ${load.partition}: ${load.nodes_idle} of ${plural(load.nodes_total, "node")} ` +
    `and ${load.cpus_idle} of ${plural(load.cpus_total, "CPU")} idle; ` +
    `${plural(load.pending_jobs, "job")} waiting for resources or priority. ` +
    "Partly used nodes count as busy.";
  if (!load.available) {
    return { text: `${label} unavailable`, details, intent: Intent.DANGER };
  }
  const busy = free === 0 || load.pending_jobs > 0;
  return {
    text: `${label} ${free}/${total} ${unit === "cpus" ? "CPUs" : "nodes"} free${waitingText(load.pending_jobs)}`,
    details,
    intent: busy ? Intent.WARNING : Intent.SUCCESS,
  };
};

/**
 * Summarise the free units of one generic resource (a GresLoad from BIOMERO
 * core), such as the a100 GPUs of the partition where GPU jobs run.
 *
 * @param {Object} gres The resource: gres ("gpu:a100"), free and total.
 * @param {?Object} partition The partition load these jobs wait in, if known.
 * @returns {{text: string, details: string, intent: string}}
 */
export const describeGresLoad = (gres, partition) => {
  const [name, type] = gres.gres.split(":");
  const label = name === "gpu" ? "GPU" : name;
  const pending = partition?.pending_jobs || 0;
  const details =
    `${gres.free} of ${gres.total} ${gres.gres} free on nodes that accept jobs` +
    (partition ? ` in partition ${partition.partition}; ` +
      `${plural(pending, "job")} waiting for resources or priority.` : ".");
  if (partition && !partition.available) {
    return { text: `${label} unavailable`, details, intent: Intent.DANGER };
  }
  const busy = gres.free === 0 || pending > 0;
  return {
    text: `${label} ${gres.free}/${gres.total}${type ? ` ${type}` : ""} free${waitingText(pending)}`,
    details,
    intent: busy ? Intent.WARNING : Intent.SUCCESS,
  };
};

const LoadTag = ({ text, details, intent }) => (
  <Tooltip content={details} position="bottom">
    <Tag minimal intent={intent} icon={intent === Intent.SUCCESS ? "tick" : "time"}>
      {text}
    </Tag>
  </Tooltip>
);

/** Compact tag for one partition's load; reusable next to a CPU/GPU choice. */
export const QueueLoadTag = ({ label, load, unit }) => (
  <LoadTag {...describeQueueLoad(label, load, unit)} />
);

/** The resources to show: those BIOMERO's GPU jobs request, else all. */
const shownGres = (gres = []) => {
  const requested = gres.filter((entry) => entry.requested);
  return requested.length ? requested : gres;
};

/**
 * How busy the CPU queue and the GPUs are, from the worker's stored check.
 *
 * @param {?Object} queueLoad The ``queue_load`` of the status response, or
 *   null when the status was not stored or the queue could not be read.
 */
const SlurmQueueIndicator = ({ queueLoad }) => {
  if (!queueLoad) return null;
  const gpuPartition = queueLoad.gpu || queueLoad.cpu;
  const gres = shownGres(queueLoad.gres);
  return (
    <div className="flex items-center space-x-2" role="group" aria-label="Slurm queue load">
      {queueLoad.cpu && <QueueLoadTag label="CPU" load={queueLoad.cpu} unit="cpus" />}
      {gres.length > 0
        ? gres.map((entry) => (
          <LoadTag key={entry.gres} {...describeGresLoad(entry, gpuPartition)} />
        ))
        : queueLoad.gpu && <QueueLoadTag label="GPU" load={queueLoad.gpu} unit="nodes" />}
    </div>
  );
};

export default SlurmQueueIndicator;
