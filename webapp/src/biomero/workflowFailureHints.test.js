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
