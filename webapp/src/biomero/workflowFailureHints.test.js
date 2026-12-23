// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { GENERIC_WORKFLOW_HINT, workflowFailureHint } from "./workflowFailureHints";

test.each([
  ["INITIALIZING", /could not start/],
  ["TRANSFERRING", /could not start/],
  ["CONVERTING", /could not start/],
  ["RUNNING", /failed on the cluster/],
  ["RETRIEVING", /still on the cluster/],
  ["POSTPROCESSING", /still on the cluster/],
])("a run that failed while %s", (phase, summary) => {
  expect(workflowFailureHint(phase).summary).toMatch(summary);
});

test("an unknown or missing phase gets the generic hint", () => {
  expect(workflowFailureHint(null)).toBe(GENERIC_WORKFLOW_HINT);
  expect(workflowFailureHint("SOMETHING_NEW")).toBe(GENERIC_WORKFLOW_HINT);
});

test("the Slurm job log is mentioned only when one is linked", () => {
  expect(workflowFailureHint("RUNNING").next).not.toMatch(/Slurm job log/);
  expect(workflowFailureHint("RUNNING", true).next).toMatch(/Slurm job log/);
});

// The texts below are the ones biomero-scripts records when the import finds no images
// and no other output was requested (the step's text and the run's text).
const NO_IMAGES_STEP = "SLURM_Import_Results.py: Import failed: No image results found to import and no other output was requested; results preserved";
const NO_IMAGES_RUN = "Import script failed: FAILED: ... Script execution failed: RuntimeError('No image results found to import and no other output was requested; results preserved')";

test.each([NO_IMAGES_STEP, NO_IMAGES_RUN])("a run with no image results and no other output says so: %s", details => {
  const hint = workflowFailureHint("RETRIEVING", false, details);
  expect(hint.summary).toMatch(/produced no images/);
  expect(hint.next).toMatch(/Measurement Tables/);
  expect(hint.next).not.toMatch(/administrator|still on the cluster/);
});

test("another retrieval failure keeps the phase hint", () => {
  const details = "SLURM_Import_Results.py: Import failed: Copy zip failed: connection lost";
  expect(workflowFailureHint("RETRIEVING", false, details).summary).toMatch(/still on the cluster/);
});

test("the success-path sentence and empty details keep the phase hint", () => {
  const success = "No image results found; nothing was imported into the selected destination";
  expect(workflowFailureHint("RETRIEVING", false, success).summary).toMatch(/still on the cluster/);
  expect(workflowFailureHint("RETRIEVING", false, "").summary).toMatch(/still on the cluster/);
  expect(workflowFailureHint("RETRIEVING", false, undefined).summary).toMatch(/still on the cluster/);
});
