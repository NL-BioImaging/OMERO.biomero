// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

// What to tell a member when a run failed, by the phase it stopped in. The phase
// names are the server's (`failed_phase` of the run detail).
const COULD_NOT_START = {
  summary: "The workflow could not start.",
  next: "Check that your input images can be opened, then use Reuse settings to run it again. If it repeats, contact your administrator.",
};
const ANALYSIS_FAILED = {
  summary: "The analysis failed on the cluster.",
  next: "Check the workflow settings, for example a value the workflow does not accept, then use Reuse settings to run it again.",
};
const SLURM_LOG_TIP = " The Slurm job log may show why.";
const RESULTS_NOT_BROUGHT_BACK = {
  summary: "The analysis finished, but its results could not be brought back into OMERO. The results are still on the cluster.",
  next: "Contact your administrator: the results can be retrieved without running the analysis again.",
};
const BY_PHASE = {
  INITIALIZING: COULD_NOT_START,
  TRANSFERRING: COULD_NOT_START,
  CONVERTING: COULD_NOT_START,
  RUNNING: ANALYSIS_FAILED,
  RETRIEVING: RESULTS_NOT_BROUGHT_BACK,
  POSTPROCESSING: RESULTS_NOT_BROUGHT_BACK,
};

export const GENERIC_WORKFLOW_HINT = {
  summary: "The workflow did not complete.",
  next: "Use Reuse settings to try again. If it fails again, send the workflow ID and the details below to your administrator.",
};

/** The hint for the phase a run failed in; a generic one when the phase is unknown. */
export const workflowFailureHint = (failedPhase, hasLogs = false) => {
  const hint = BY_PHASE[failedPhase] || GENERIC_WORKFLOW_HINT;
  // Point to the Slurm job log only when one is linked in the details.
  return hint === ANALYSIS_FAILED && hasLogs ? { ...hint, next: hint.next + SLURM_LOG_TIP } : hint;
};
