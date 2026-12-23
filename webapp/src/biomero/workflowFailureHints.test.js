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

test("a run with no image results and no other output says so", () => {
  const hint = workflowFailureHint("RETRIEVING", false, "no_image_results");
  expect(hint.summary).toMatch(/produced no images/);
  expect(hint.next).toMatch(/Measurement Tables/);
  expect(hint.next).not.toMatch(/administrator|still on the cluster/);
});

test("a job the cluster refused tells the member to ask the administrator, not to run it again", () => {
  const hint = workflowFailureHint("INITIALIZING", false, "cluster_refused");
  expect(hint.summary).toBe("The cluster refused the job.");
  expect(hint.next).toMatch(/Ask your administrator to check the workflow's resource settings/);
  expect(hint.next).toMatch(/same settings will not help/);
});

test("no or an unknown reason keeps the phase hint", () => {
  expect(workflowFailureHint("RETRIEVING", false, null).summary).toMatch(/still on the cluster/);
  expect(workflowFailureHint("RETRIEVING", false, "something_new").summary).toMatch(/still on the cluster/);
  expect(workflowFailureHint("RETRIEVING").summary).toMatch(/still on the cluster/);
});

test("the generic hint sends the workflow ID, not details below", () => {
  expect(GENERIC_WORKFLOW_HINT.next).toMatch(/send the workflow ID to your administrator/);
  expect(GENERIC_WORKFLOW_HINT.next).not.toMatch(/details below/);
});
