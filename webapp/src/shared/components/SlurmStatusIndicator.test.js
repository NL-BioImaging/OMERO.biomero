import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import SlurmStatusIndicator from "./SlurmStatusIndicator";
import { fetchSlurmStatus } from "../../apiService";

const mockUpdateState = jest.fn();
jest.mock("../../AppContext", () => ({
  useAppContext: () => ({ updateState: mockUpdateState }),
}));
jest.mock("../../apiService", () => ({ fetchSlurmStatus: jest.fn() }));

const checking = { status: "checking", message: "Checking the SLURM cluster...", icon: "time", intent: "none", workflow_versions: {} };
const online = {
  status: "online", message: "ok", icon: "tick-circle", intent: "success", last_checked: "2026-12-22T10:00:00Z",
  workflow_versions: { cellpose: { available_versions: ["v1.10.0", "v1.9.0"], latest_version: "v1.10.0" } },
};

const flush = async (ms = 0) => { await act(async () => { jest.advanceTimersByTime(ms); }); };
const slurmStatuses = () => mockUpdateState.mock.calls.map(([patch]) => patch.slurmStatus);

beforeEach(() => {
  jest.useFakeTimers();
  mockUpdateState.mockClear();
  fetchSlurmStatus.mockReset();
});
afterEach(() => jest.useRealTimers());

test("polls every 2 s while the answer is checking, keeps slurmStatus unset, then shows the versions", async () => {
  fetchSlurmStatus.mockResolvedValueOnce(checking).mockResolvedValueOnce(checking).mockResolvedValue(online);
  render(<SlurmStatusIndicator />);
  await flush();
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(1);
  expect(slurmStatuses()).toEqual([undefined]);
  await flush(1999);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(1);
  await flush(1);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(2);
  await flush(2000);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(3);
  expect(mockUpdateState).toHaveBeenLastCalledWith(expect.objectContaining({
    slurmStatus: "online", workflowVersions: online.workflow_versions }));
  await flush(10000);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(3); // answered: no more polling
});

test("stops polling on unmount", async () => {
  fetchSlurmStatus.mockResolvedValue(checking);
  const { unmount } = render(<SlurmStatusIndicator />);
  await flush();
  unmount();
  await flush(10000);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(1);
});

test("does not poll in a hidden tab and resumes when it is shown", async () => {
  fetchSlurmStatus.mockResolvedValue(checking);
  render(<SlurmStatusIndicator />);
  await flush();
  Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
  await flush(2000);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(1);
  Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(2);
});

test("gives up after the polling limit and reports unknown", async () => {
  fetchSlurmStatus.mockResolvedValue(checking);
  render(<SlurmStatusIndicator />);
  await flush();
  for (let i = 0; i < 50; i += 1) await flush(2000);
  const calls = fetchSlurmStatus.mock.calls.length;
  expect(slurmStatuses().pop()).toBe("unknown");
  await flush(10000);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(calls);
});

test("the refresh button asks for a new check", async () => {
  fetchSlurmStatus.mockResolvedValue(online);
  render(<SlurmStatusIndicator />);
  await flush();
  expect(fetchSlurmStatus).toHaveBeenLastCalledWith(false);
  fireEvent.click(screen.getAllByRole("button")[0]);
  await flush();
  expect(fetchSlurmStatus).toHaveBeenLastCalledWith(true);
});

test("a failed submit asks for a new check", async () => {
  fetchSlurmStatus.mockResolvedValue(online);
  const { rerender } = render(<SlurmStatusIndicator onWorkflowError={0} />);
  await flush();
  rerender(<SlurmStatusIndicator onWorkflowError={1} />);
  await flush(500);
  expect(fetchSlurmStatus).toHaveBeenLastCalledWith(true);
});

test("an offline answer is passed on and not polled", async () => {
  fetchSlurmStatus.mockResolvedValue({ status: "offline", message: "down", icon: "error", intent: "danger", workflow_versions: {} });
  render(<SlurmStatusIndicator />);
  await flush();
  expect(slurmStatuses()).toEqual(["offline"]);
  await flush(10000);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(1);
});

test("a long check window widens the polling limit", async () => {
  fetchSlurmStatus.mockResolvedValue({ ...checking, check_window: 330 });
  render(<SlurmStatusIndicator />);
  await flush();
  for (let i = 0; i < 100; i += 1) await flush(2000); // 200 s
  expect(slurmStatuses().pop()).toBeUndefined();
  expect(fetchSlurmStatus.mock.calls.length).toBeGreaterThan(90);
});
