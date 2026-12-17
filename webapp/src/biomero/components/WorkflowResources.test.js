// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import WorkflowResources, { workflowResourceNotes } from "./WorkflowResources";
import { fetchWorkflowResources } from "../../apiService";

jest.mock("../../apiService", () => ({ fetchWorkflowResources: jest.fn() }));

const resources = (partition, gres = null, gpus = null, requestsGpu = false) => ({
  partition, gres, gpus, requestsGpu,
});

const response = (injectGpuFlag = true) => ({
  injectGpuFlag,
  workflows: [
    { name: "cellpose", cpu: resources("batch"),
      gpu: resources("gpu", "gpu:a100:1", null, true) },
    { name: "stardist", cpu: resources("gpu-old", "gpu:1", null, true),
      gpu: resources("gpu-old", "gpu:1", null, true) },
    { name: "plain", cpu: resources(null), gpu: resources(null) },
  ],
});

test("lists the partition and gres of the CPU and the GPU run of each workflow", async () => {
  fetchWorkflowResources.mockResolvedValue(response());
  render(<WorkflowResources />);

  const row = (await screen.findByText("cellpose")).closest("tr");
  const [, cpuRun, gpuRun] = row.querySelectorAll("td");
  expect(cpuRun).toHaveTextContent(/^batch$/);
  expect(gpuRun).toHaveTextContent("gpu");
  expect(gpuRun).toHaveTextContent("gres gpu:a100:1");
  expect(cpuRun).not.toHaveTextContent("gres");
  expect(screen.getByText("plain").closest("tr")).toHaveTextContent("(scheduler default)");
});

test("flags a CPU run that also requests a GPU, and only that workflow", async () => {
  fetchWorkflowResources.mockResolvedValue(response());
  render(<WorkflowResources />);

  await screen.findByText("stardist");
  expect(screen.getAllByText("CPU runs also request a GPU")).toHaveLength(1);
  expect(screen.getByText("stardist").closest("tr"))
    .toHaveTextContent("CPU runs also request a GPU");
});

test("notes say the run choice changes nothing when inject_gpu_flag is off", () => {
  const workflow = response().workflows[0];
  expect(workflowResourceNotes(workflow, false).map((n) => n.text)).toEqual([
    "per-run CPU/GPU choice does not change Slurm resources",
  ]);
  expect(workflowResourceNotes(workflow, true)).toEqual([]);
});

test("shows an error and can refresh", async () => {
  fetchWorkflowResources.mockRejectedValueOnce(new Error("403"));
  fetchWorkflowResources.mockResolvedValueOnce(response());
  render(<WorkflowResources />);

  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
  await waitFor(() => expect(screen.getByText("cellpose")).toBeInTheDocument());
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("says so when no workflow is configured", async () => {
  fetchWorkflowResources.mockResolvedValue({ injectGpuFlag: true, workflows: [] });
  render(<WorkflowResources />);

  expect(await screen.findByText("No workflows are configured.")).toBeInTheDocument();
});
