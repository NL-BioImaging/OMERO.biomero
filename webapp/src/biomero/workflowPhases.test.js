// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { currentTaskLabel } from "./workflowPhases";

test("a final run has no current task", () => {
  for (const status of ["DONE", "FAILED", "CANCELLED"]) {
    expect(currentTaskLabel({ status, task: "SLURM_Import_Results.py" })).toBe("-");
  }
});

test("a phase of its own shows its name, not the internal script", () => {
  expect(currentTaskLabel({ status: "TRANSFERRING", task: "_SLURM_Image_Transfer.py" })).toBe("Sending data");
  expect(currentTaskLabel({ status: "CONVERTING", task: "SLURM_Remote_Conversion.py" })).toBe("Converting");
  expect(currentTaskLabel({ status: "IMPORTING", task: "SLURM_Import_Results.py" })).toBe("Bringing results back");
  expect(currentTaskLabel({ status: "RETRIEVING", task: "SLURM_Get_Results.py" })).toBe("Bringing results back");
});

test("while the analysis runs, the workflow's own task is shown", () => {
  expect(currentTaskLabel({ status: "JOB_RUNNING", task: "cellpose" })).toBe("cellpose");
  expect(currentTaskLabel({ status: "JOB_RUNNING", task: "" })).toBe("-");
});
