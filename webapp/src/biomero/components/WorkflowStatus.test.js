// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import WorkflowStatus from "./WorkflowStatus";
import {
  fetchWorkflowHistory, fetchWorkflowHistoryDetail, fetchWorkflowJobs, fetchWorkflowStats,
} from "../../apiService";
import { POLL_INTERVAL_MS } from "../../shared/usePolling";

jest.mock("../../apiService", () => ({
  fetchWorkflowHistory: jest.fn(), fetchWorkflowHistoryDetail: jest.fn(),
  fetchWorkflowJobs: jest.fn(), fetchWorkflowStats: jest.fn(),
}));

const ID = "aaaaaaaa-1111-2222-3333-444444444444";
const run = (overrides = {}) => ({
  workflow_id: ID, workflow_name: "cellpose", status: "DONE", progress: "100%", task: "Done",
  started: "2026-12-01T10:00:00Z", user_name: "alice", group_name: "lab", ...overrides,
});
const page = (runs, extra = {}) => ({ runs, total: runs.length, has_more: false, offset: 0, ...extra });
const detail = (overrides = {}) => ({
  ...run(), ended: "2026-12-01T10:05:00Z", form: { version: "v1.2", IDs: [], use_gpu: true }, outputs: [],
  phases: ["INITIALIZING", "TRANSFERRING", "CONVERTING", "RUNNING", "RETRIEVING", "POSTPROCESSING", "DONE"],
  phase: "DONE", failed_phase: null, error: null, logs: [], rerun_error: null,
  steps: [{ task_id: "t1", name: "cellpose", version: "v1.2", status: "DONE", started: "2026-12-01T10:00:00Z",
    ended: "2026-12-01T10:04:00Z", error: null, jobs: [{ slurm_job_id: "4242", state: "COMPLETED", progress: "100" }] }],
  ...overrides,
});
const settle = async () => { await act(async () => { await Promise.resolve(); }); };
const lastParams = () => fetchWorkflowHistory.mock.calls[fetchWorkflowHistory.mock.calls.length - 1][3];

beforeEach(() => {
  jest.useFakeTimers();
  [fetchWorkflowHistory, fetchWorkflowHistoryDetail, fetchWorkflowJobs, fetchWorkflowStats].forEach(mock => mock.mockReset());
  fetchWorkflowStats.mockResolvedValue({ by_workflow: [{ name: "cellpose", version: "v1.2", runs: 3, average_seconds: 300 }],
    per_day: [{ day: "2026-12-01", runs: 3 }], jobs_by_state: [{ state: "COMPLETED", jobs: 3 }] });
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
});
afterEach(() => { jest.useRealTimers(); });

test("shows runs with tinted rows, the stored progress text and a link to the results", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([
    run(), run({ workflow_id: "bbbbbbbb-1111-2222-3333-444444444444", status: "FAILED", progress: "40%" }),
  ]));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  expect(screen.getByRole("row", { name: /DONE/ })).toHaveClass("bg-green-50");
  expect(screen.getByRole("row", { name: /FAILED/ })).toHaveClass("bg-red-50");
  expect(screen.getByText("100%")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "aaaaaaaa" })).toHaveAttribute("href",
    `/webclient/search/?search_query=${encodeURIComponent(`"${ID}"`)}`);
  expect(screen.getByRole("button", { name: /Results of run aaaaaaaa/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Details of run bbbbbbbb/ })).toBeInTheDocument();
});

test("the current task column hides internal script names", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([
    run({ task: "SLURM_Import_Results.py" }),
    run({ workflow_id: "cccccccc-1111-2222-3333-444444444444", status: "TRANSFERRING", task: "_SLURM_Image_Transfer.py" }),
  ]));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  expect(screen.queryByText(/SLURM_Import_Results|_SLURM_Image_Transfer/)).not.toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "Sending data" })).toBeInTheDocument();
});

test("a running run shows live elapsed time that grows without a refetch", async () => {
  jest.setSystemTime(new Date("2026-12-01T10:02:00Z"));
  fetchWorkflowHistory.mockResolvedValue(page([run({ status: "RUNNING", progress: "10%" })]));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  expect(screen.getByRole("cell", { name: "2m" })).toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(60000); });
  expect(screen.getByRole("cell", { name: "3m" })).toBeInTheDocument();
});

test("filters by status and member scope, and members get no all-users switch", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  expect(lastParams()).toMatchObject({ scope: "mine", group: "current", status: "all" });
  expect(screen.queryByRole("checkbox", { name: "All users" })).not.toBeInTheDocument();
  userEvent.selectOptions(screen.getByRole("combobox"), "failed");
  await settle();
  expect(lastParams()).toMatchObject({ status: "failed", offset: 0 });
});

test("an administrator can see all users and then sees user and group columns", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  render(<WorkflowStatus active isAdmin onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("checkbox", { name: "All users" }));
  await settle();
  expect(lastParams().scope).toBe("all");
  expect(screen.getByRole("columnheader", { name: /^User/ })).toBeInTheDocument();
  expect(screen.getByText("alice")).toBeInTheDocument();
});

test("refreshes every poll interval", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  const calls = fetchWorkflowHistory.mock.calls.length;
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
  expect(fetchWorkflowHistory.mock.calls.length).toBe(calls + 1);
});

test("a finished run opens with its phases, steps and Slurm job, and its settings can be reused", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({ logs: [{ file_id: 77, name: "slurm-4242.out" }] }));
  const onReuse = jest.fn();
  render(<WorkflowStatus active isAdmin={false} onReuse={onReuse} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Results of run/ }));
  await settle();
  expect(fetchWorkflowHistoryDetail).toHaveBeenCalledWith(ID, expect.any(AbortSignal), false);
  const stepper = screen.getByRole("list", { name: "Progress" });
  expect(within(stepper).getByText("Analysis")).toBeInTheDocument();
  expect(screen.getByText("4242")).toBeInTheDocument();
  expect(screen.getByText(/GPU/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /slurm-4242.out/ })).toHaveAttribute("href", "/webclient/get_original_file/77/");
  userEvent.click(screen.getByRole("button", { name: "Reuse settings" }));
  expect(onReuse).toHaveBeenCalledWith(ID);
});

test("a failed run explains what went wrong, folds the raw error (sent to administrators) and offers to reuse the settings", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run({ status: "FAILED" })]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({
    status: "FAILED", phase: "RUNNING", failed_phase: "RUNNING", error: "Exit code 1",
    steps: [{ task_id: "t1", name: "cellpose", version: "v1.2", status: "FAILED", started: "2026-12-01T10:00:00Z",
      ended: "2026-12-01T10:04:00Z", error: "CUDA out of memory", jobs: [] }],
  }));
  const onReuse = jest.fn();
  render(<WorkflowStatus active isAdmin={false} onReuse={onReuse} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
  await settle();
  expect(screen.getByText("The analysis failed on the cluster.")).toBeInTheDocument();
  expect(screen.queryByText(/CUDA out of memory/, { selector: "pre" })).not.toBeInTheDocument();
  userEvent.click(screen.getByRole("button", { name: "Details" }));
  expect(screen.getByText(/CUDA out of memory/, { selector: "pre" })).toBeVisible();
  userEvent.click(screen.getByRole("button", { name: "Reuse settings" }));
  expect(onReuse).toHaveBeenCalledWith(ID);
});

test("a run that produced no images explains how to get an output, keeps the raw text and offers to reuse the settings", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run({ status: "FAILED" })]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({
    status: "FAILED", phase: "RETRIEVING", failed_phase: "RETRIEVING", failure_reason: "no_image_results",
    steps: [{ task_id: "t1", name: "SLURM_Import_Results.py", version: null, status: "FAILED", started: "2026-12-01T10:00:00Z",
      ended: "2026-12-01T10:04:00Z", jobs: [],
      error: "Import failed: No image results found to import and no other output was requested; results preserved" }],
  }));
  const onReuse = jest.fn();
  render(<WorkflowStatus active isAdmin={false} onReuse={onReuse} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
  await settle();
  expect(screen.getByText(/produced no images, and images were the only output you asked for/)).toBeInTheDocument();
  expect(screen.getByText(/Measurement Tables or Individual file annotations/)).toBeInTheDocument();
  expect(screen.queryByText(/could not be brought back/)).not.toBeInTheDocument();
  userEvent.click(screen.getByRole("button", { name: "Details" }));
  expect(screen.getByText(/No image results found to import/, { selector: "pre" })).toBeVisible();
  userEvent.click(screen.getByRole("button", { name: "Reuse settings" }));
  expect(onReuse).toHaveBeenCalledWith(ID);
});

test("a member gets the summary and no Details when the server sent no recorded text", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run({ status: "FAILED" })]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({
    status: "FAILED", phase: "RETRIEVING", failed_phase: "RETRIEVING", error: null, failure_reason: "no_image_results", notes: [],
    steps: [{ task_id: "t1", name: "SLURM_Import_Results.py", version: null, status: "FAILED", started: "2026-12-01T10:00:00Z",
      ended: "2026-12-01T10:04:00Z", jobs: [], error: null }],
  }));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
  await settle();
  expect(screen.getByText(/produced no images/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Details" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reuse settings" })).toBeInTheDocument();
});

test("a failed run without a reason code tells the member to send the workflow ID to the administrator", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run({ status: "FAILED" })]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({ status: "FAILED", failed_phase: null, error: null, failure_reason: null, notes: [] }));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
  await settle();
  expect(screen.getByText("The workflow did not complete.")).toBeInTheDocument();
  expect(screen.getByText(/send the workflow ID to your administrator/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Details" })).not.toBeInTheDocument();
});

test("a job without a state shows a dash instead of an empty tag", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({
    steps: [{ task_id: "t1", name: "cellpose", version: "v1.2", status: "DONE", started: "2026-12-01T10:00:00Z",
      ended: "2026-12-01T10:04:00Z", error: null, jobs: [{ slurm_job_id: "5151", state: null, progress: null }] }],
  }));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Results of run/ }));
  await settle();
  const cell = screen.getByText("5151").closest("div");
  expect(cell).toHaveTextContent("5151 -");
  expect(cell.querySelector(".bp3-tag, .bp4-tag")).toBeNull();
});

test("statistics load only once they are opened", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  expect(fetchWorkflowStats).not.toHaveBeenCalled();
  userEvent.click(screen.getByRole("button", { name: "Statistics" }));
  await settle();
  expect(fetchWorkflowStats).toHaveBeenCalledTimes(1);
  expect(fetchWorkflowStats.mock.calls[0][0].status).toBeUndefined();
  expect(screen.getByText("Task runs per workflow and version")).toBeInTheDocument();
  expect(screen.getByText("5m 00s")).toBeInTheDocument();
  expect(screen.queryByText("[object Object]")).not.toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Task runs per workflow and version" })).getByText("3")).toBeInTheDocument();
});

test("the Slurm jobs tab lists the jobs", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  fetchWorkflowJobs.mockResolvedValue({ jobs: [{ slurm_job_id: "4242", state: "COMPLETED", progress: "100", task_name: "cellpose",
    task_version: "v1.2", user_name: "alice", group_name: "lab", started: "2026-12-01T10:00:00Z", ended: "2026-12-01T10:04:00Z" }],
  total: 1, has_more: false, offset: 0 });
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("tab", { name: "Slurm jobs" }));
  await settle();
  expect(screen.getByText("4242")).toBeInTheDocument();
  expect(screen.getByText("COMPLETED")).toBeInTheDocument();
});

test("a running run is refreshed with the light answer and read completely once it has finished", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run({ status: "RUNNING" })]));
  fetchWorkflowHistoryDetail.mockResolvedValueOnce(detail({ status: "RUNNING", phase: "RUNNING" }))
    .mockResolvedValueOnce({ workflow_id: ID, status: "DONE", steps: detail().steps, phases: detail().phases, phase: "DONE", failed_phase: null })
    .mockResolvedValueOnce(detail({ outputs: [] }));
  render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
  await settle();
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
  await settle();
  expect(fetchWorkflowHistoryDetail.mock.calls.map(call => call[2] || false)).toEqual([false, true, false]);
});
