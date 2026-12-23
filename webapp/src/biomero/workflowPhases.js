// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

// What each server-side phase means to a user.
export const PHASE_LABELS = {
  INITIALIZING: "Starting", TRANSFERRING: "Sending data", CONVERTING: "Converting", RUNNING: "Analysis",
  RETRIEVING: "Bringing results back", POSTPROCESSING: "Finishing", DONE: "Done",
};

const FINAL = ["DONE", "FAILED", "CANCELLED"];

/**
 * The "current task" of a run in the list. A final run has none. A run in a phase of its own
 * (sending data, converting, bringing results back, ...) shows that phase's name, not the
 * internal script that does the work; while the analysis itself runs, the task is the workflow.
 */
export const currentTaskLabel = run => {
  if (FINAL.includes(run.status)) return "-";
  const phase = run.status === "IMPORTING" ? "RETRIEVING" : run.status;
  return PHASE_LABELS[phase] || run.task || "-";
};
