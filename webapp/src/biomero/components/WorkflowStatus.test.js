// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import WorkflowStatus from "./WorkflowStatus";
import {
  cancelWorkflowRun, fetchWorkflowHistory, fetchWorkflowHistoryDetail, fetchWorkflowHistoryLog, fetchWorkflowJobs, fetchWorkflowStats,
} from "../../apiService";
import { POLL_INTERVAL_MS } from "../../shared/usePolling";

jest.mock("../../apiService", () => ({
  cancelWorkflowRun: jest.fn(),
  fetchWorkflowHistory: jest.fn(), fetchWorkflowHistoryDetail: jest.fn(), fetchWorkflowHistoryLog: jest.fn(),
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
  [cancelWorkflowRun, fetchWorkflowHistory, fetchWorkflowHistoryDetail, fetchWorkflowHistoryLog, fetchWorkflowJobs, fetchWorkflowStats].forEach(mock => mock.mockReset());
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

test("the output of the script that started the run is linked for its owner, the worker log is for administrators only", async () => {
  fetchWorkflowHistory.mockResolvedValue(page([run()]));
  fetchWorkflowHistoryDetail.mockResolvedValue(detail({ script_output: [{ file_id: 88, name: "stdout" }] }));
  const { unmount } = render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Results of run/ }));
  await settle();
  expect(screen.getByRole("link", { name: /stdout/ })).toHaveAttribute("href", "/webclient/get_original_file/88/");
  expect(screen.queryByRole("button", { name: "Worker log" })).not.toBeInTheDocument();
  unmount();
  fetchWorkflowHistoryLog.mockResolvedValue({ available: true, files: [{ name: "biomero.log", text: "run started", truncated: false }] });
  render(<WorkflowStatus active isAdmin onReuse={jest.fn()} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Results of run/ }));
  await settle();
  expect(fetchWorkflowHistoryLog).not.toHaveBeenCalled();
  userEvent.click(screen.getByRole("button", { name: "Worker log" }));
  await settle();
  expect(fetchWorkflowHistoryLog).toHaveBeenCalledWith(ID, expect.any(AbortSignal));
  expect(screen.getByText("run started")).toBeInTheDocument();
});

describe("aborting a run", () => {
  const RUNNING = run({ status: "RUNNING", progress: "10%", can_cancel: true });
  const OTHER_ID = "bbbbbbbb-1111-2222-3333-444444444444";

  test("Abort is offered only where the server says can_cancel", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([RUNNING,
      run({ workflow_id: OTHER_ID, status: "RUNNING", can_cancel: false }),
      run({ workflow_id: "cccccccc-1111-2222-3333-444444444444", status: "DONE", can_cancel: false })]));
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    expect(screen.getAllByRole("button", { name: /^Abort run/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Abort run aaaaaaaa" })).toBeInTheDocument();
  });

  test("asks for confirmation, sends the reason, shows the answer and then refreshes with the run cancelling", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([RUNNING]));
    cancelWorkflowRun.mockResolvedValue({ outcome: "requested", message: "Cancel requested. The run stops at its next step." });
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: "Abort run aaaaaaaa" }));
    expect(screen.getByText("Abort this run?")).toBeInTheDocument();
    expect(cancelWorkflowRun).not.toHaveBeenCalled();
    userEvent.type(screen.getByLabelText("Reason (optional)"), " wrong diameter ");
    const calls = fetchWorkflowHistory.mock.calls.length;
    userEvent.click(screen.getByRole("button", { name: "Abort run" }));
    await settle();
    expect(cancelWorkflowRun).toHaveBeenCalledWith(ID, "wrong diameter");
    expect(screen.getByRole("status")).toHaveTextContent("Cancel requested. The run stops at its next step.");
    expect(fetchWorkflowHistory.mock.calls.length).toBe(calls + 1);
    userEvent.click(screen.getByRole("button", { name: "Done" }));
    await settle();
    expect(screen.getByRole("row", { name: /CANCELLING/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Abort run/ })).not.toBeInTheDocument();
  });

  test("Keep running closes the dialog without asking the server", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([RUNNING]));
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: "Abort run aaaaaaaa" }));
    userEvent.click(screen.getByRole("button", { name: "Keep running" }));
    await act(async () => { jest.advanceTimersByTime(500); });
    expect(cancelWorkflowRun).not.toHaveBeenCalled();
    expect(screen.queryByText("Abort this run?")).not.toBeInTheDocument();
  });

  test("a refusal stays in the dialog and the run keeps its Abort button", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([RUNNING]));
    cancelWorkflowRun.mockRejectedValue({ response: { data: { error: "Run not found." } } });
    jest.spyOn(console, "error").mockImplementation(() => {});
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: "Abort run aaaaaaaa" }));
    userEvent.click(screen.getByRole("button", { name: "Abort run" }));
    await settle();
    expect(screen.getByRole("alert")).toHaveTextContent("Run not found.");
    userEvent.click(screen.getByRole("button", { name: "Keep running" }));
    expect(screen.getByRole("row", { name: /RUNNING/ })).toBeInTheDocument();
  });

  test("a run that finished meanwhile is not marked cancelling", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([RUNNING]));
    cancelWorkflowRun.mockResolvedValue({ outcome: "finished", message: "This run already finished; there is nothing to cancel." });
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: "Abort run aaaaaaaa" }));
    userEvent.click(screen.getByRole("button", { name: "Abort run" }));
    await settle();
    expect(screen.getByRole("status")).toHaveTextContent("already finished");
    userEvent.click(screen.getByRole("button", { name: "Done" }));
    await settle();
    expect(screen.queryByRole("row", { name: /CANCELLING/ })).not.toBeInTheDocument();
  });

  test("shows cancelling and cancelled runs with their own tag, tint and filter", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([
      run({ status: "CANCELLING", progress: "40%", can_cancel: false }),
      run({ workflow_id: OTHER_ID, status: "CANCELLED", progress: "40%", can_cancel: false })]));
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    expect(screen.getByRole("row", { name: /CANCELLING/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /CANCELLED/ })).toHaveClass("bg-yellow-50");
    expect(screen.queryByRole("button", { name: /^Abort run/ })).not.toBeInTheDocument();
    userEvent.selectOptions(screen.getByRole("combobox"), "cancelled");
    await settle();
    expect(lastParams()).toMatchObject({ status: "cancelled" });
  });

  test("the run detail offers Abort when it can_cancel and refreshes completely after the answer", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([RUNNING]));
    fetchWorkflowHistoryDetail.mockResolvedValueOnce(detail({ status: "RUNNING", phase: "RUNNING", can_cancel: true, cancel_requested: false }))
      .mockResolvedValue(detail({ status: "RUNNING", phase: "RUNNING", can_cancel: false, cancel_requested: true,
        cancel_reason: "wrong diameter", cancel_requested_by_name: "Alice Owner" }));
    cancelWorkflowRun.mockResolvedValue({ outcome: "requested", message: "Cancel requested." });
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
    await settle();
    // The list row has an Abort button too; the drawer's comes last.
    userEvent.click(screen.getAllByRole("button", { name: /^Abort run/ }).pop());
    userEvent.click(screen.getByRole("button", { name: "Abort run" }));
    await settle();
    await settle();
    expect(fetchWorkflowHistoryDetail.mock.calls[fetchWorkflowHistoryDetail.mock.calls.length - 1][2]).toBe(false);
    expect(screen.getByText(/Requested by Alice Owner\. Reason: wrong diameter/)).toBeInTheDocument();
    expect(screen.queryAllByRole("button", { name: /^Abort run/ })).toHaveLength(0);
    expect(screen.getAllByText("CANCELLING").length).toBeGreaterThan(1);
  });

  test("a cancelled run's detail names who stopped it and has no failure hint", async () => {
    fetchWorkflowHistory.mockResolvedValue(page([run({ status: "CANCELLED" })]));
    fetchWorkflowHistoryDetail.mockResolvedValue(detail({
      status: "CANCELLED", phase: null, failed_phase: "RUNNING", cancel_requested: true, can_cancel: false,
      cancel_requested_by_name: "Alice Owner", cancel_reason: null,
      steps: [{ task_id: "t1", name: "cellpose", version: "v1.2", status: "CANCELLED", started: "2026-12-01T10:00:00Z",
        ended: null, error: null, jobs: [] }],
    }));
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
    await settle();
    expect(screen.getByText(/This run was cancelled\. Requested by Alice Owner\./)).toBeInTheDocument();
    expect(screen.queryByText("The analysis failed on the cluster.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Abort run/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reuse settings" })).toBeInTheDocument();
  });

  describe("a failed batched run", () => {
    const CHILD = "cccccccc-1111-2222-3333-444444444444";
    const batch = { role: "parent", total: 2, children: [
      { workflow_id: CHILD, index: 1, status: "FAILED" },
      { workflow_id: "dddddddd-1111-2222-3333-444444444444", index: 2, status: "DONE" }] };
    const open = async () => {
      fetchWorkflowHistory.mockResolvedValue(page([run({ status: "FAILED" })]));
      fetchWorkflowHistoryDetail.mockImplementation(async id => id === ID ?
        detail({ status: "FAILED", phase: null, failed_phase: "RETRIEVING", batch }) :
        detail({ workflow_id: id, status: "FAILED", phase: null, failed_phase: "RETRIEVING",
          batch: { role: "child", parent_id: ID, index: 1, total: 2, children: batch.children }, parent_run: { status: "FAILED" } }));
      render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
      await settle();
      userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
      await settle();
    };

    test("shows the shared phase hint and a batch list that opens a batch and the whole run again", async () => {
      await open();
      expect(screen.getByText(/could not be brought back into OMERO/)).toBeInTheDocument();
      userEvent.click(screen.getByRole("button", { name: "Choose whole run or batch" }));
      userEvent.click(screen.getByRole("menuitem", { name: /Batch 1/ }));
      await settle();
      expect(fetchWorkflowHistoryDetail.mock.calls.map(call => call[0])).toContain(CHILD);
      expect(screen.getByRole("button", { name: "Choose whole run or batch" })).toHaveTextContent("Batch 1 of 2");
      userEvent.click(screen.getByRole("button", { name: "Choose whole run or batch" }));
      userEvent.click(screen.getByRole("menuitem", { name: /Whole run/ }));
      await settle();
      expect(fetchWorkflowHistoryDetail.mock.calls[fetchWorkflowHistoryDetail.mock.calls.length - 1][0]).toBe(ID);
    });
  });

  describe("outcome notes of a cancelled run", () => {
    // The server finds the allow-listed sentences in the recorded text and sends them as `notes`
    // (Python tests cover the matching); the page prints what it is sent, and never the recorded text.
    const ENDED = "Slurm job 4242 had already ended (COMPLETED); its results were not imported.";
    const STOPPED = "The import of the results was stopped; results already imported or queued for import stay in OMERO.";
    const open = async (notes, error = null) => {
      fetchWorkflowHistory.mockResolvedValue(page([run({ status: "CANCELLED" })]));
      fetchWorkflowHistoryDetail.mockResolvedValue(detail({
        status: "CANCELLED", phase: null, failed_phase: "RUNNING", cancel_requested: true, can_cancel: false,
        cancel_requested_by_name: "Alice Owner", cancel_reason: "wrong diameter", error, notes, steps: [] }));
      render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
      await settle();
      userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
      await settle();
    };

    test("shows why the step is done while the run is cancelled, next to who asked and why", async () => {
      await open([ENDED]);
      expect(screen.getByText(/This run was cancelled\. Requested by Alice Owner\. Reason: wrong diameter/)).toBeInTheDocument();
      expect(screen.getByText(ENDED)).toBeInTheDocument();
    });

    test("shows both sentences of a run aborted while its results were imported", async () => {
      await open([ENDED, STOPPED]);
      expect(screen.getByText(ENDED)).toBeInTheDocument();
      expect(screen.getByText(STOPPED)).toBeInTheDocument();
    });

    test("shows nothing extra without notes, and never the recorded error text", async () => {
      await open([], "Cancelled by Alice Owner. Traceback (most recent call last): boom");
      expect(screen.getByText(/This run was cancelled\./)).toBeInTheDocument();
      expect(screen.queryByText(/Traceback|boom|already ended/)).not.toBeInTheDocument();
    });

    test("an answer without notes does not break the banner", async () => {
      await open(undefined);
      expect(screen.getByText(/This run was cancelled\./)).toBeInTheDocument();
    });
  });

  test("the answer stays readable when a refresh makes the run no longer cancellable", async () => {
    fetchWorkflowHistory.mockResolvedValueOnce(page([RUNNING]))
      .mockResolvedValue(page([run({ status: "CANCELLING", can_cancel: false })]));
    fetchWorkflowHistoryDetail.mockResolvedValueOnce(detail({ status: "RUNNING", phase: "RUNNING", can_cancel: true }))
      .mockResolvedValue(detail({ status: "RUNNING", phase: "RUNNING", can_cancel: false, cancel_requested: true }));
    cancelWorkflowRun.mockResolvedValue({ outcome: "requested", message: "Cancel requested." });
    render(<WorkflowStatus active isAdmin={false} onReuse={jest.fn()} />);
    await settle();
    userEvent.click(screen.getByRole("button", { name: /Details of run/ }));
    await settle();
    userEvent.click(screen.getAllByRole("button", { name: /^Abort run/ }).pop());
    userEvent.click(screen.getByRole("button", { name: "Abort run" }));
    await settle();
    await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
    await settle();
    expect(screen.getByText("Cancel requested.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();
  });
});
