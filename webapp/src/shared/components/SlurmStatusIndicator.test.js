// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import SlurmStatusIndicator, { STATUS_REFRESH_MAX_POLLS, STATUS_REFRESH_POLL_MS } from "./SlurmStatusIndicator";
import { fetchSlurmStatus, requestSlurmStatusRefresh } from "../../apiService";
import { useAppContext } from "../../AppContext";

jest.mock("../../apiService", () => ({
  fetchSlurmStatus: jest.fn(),
  requestSlurmStatusRefresh: jest.fn(),
}));
jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));

const cpu = {
  partition: "normal", available: true, nodes_idle: 2, nodes_total: 3,
  cpus_idle: 14, cpus_total: 24, pending_jobs: 0,
};
const status = (lastChecked, overrides = {}) => ({
  status: "online", message: "SLURM cluster is available.", icon: "tick-circle",
  intent: "success", last_checked: lastChecked, workflow_versions: {},
  stored: true, queue_load: { cpu, gpu: null, gres: [] }, ...overrides,
});
const flush = async () => { await act(async () => { await Promise.resolve(); }); };
const advance = async (ms) => { await act(async () => { jest.advanceTimersByTime(ms); }); await flush(); };

const updateState = jest.fn();

beforeEach(() => {
  jest.useFakeTimers();
  fetchSlurmStatus.mockReset();
  requestSlurmStatusRefresh.mockReset();
  updateState.mockReset();
  useAppContext.mockReturnValue({ updateState });
});

afterEach(() => { jest.useRealTimers(); });

test("shows the stored queue load inside the status", async () => {
  fetchSlurmStatus.mockResolvedValue(status("2026-12-16T10:00:00+00:00"));
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();
  expect(screen.getByText("online")).toBeInTheDocument();
  expect(screen.getByText("CPU 14/24 CPUs free")).toBeInTheDocument();
});

test("shows no queue load when the status was not stored", async () => {
  fetchSlurmStatus.mockResolvedValue(status("2026-12-16T10:00:00", { stored: undefined, queue_load: undefined }));
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();
  expect(screen.getByText("online")).toBeInTheDocument();
  expect(screen.queryByText(/CPUs free/)).not.toBeInTheDocument();
});

test("hides the queue load of an offline cluster", async () => {
  fetchSlurmStatus.mockResolvedValue(status("2026-12-16T10:00:00+00:00", { status: "offline", intent: "danger" }));
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();
  expect(screen.queryByText(/CPUs free/)).not.toBeInTheDocument();
});

test("check now reads the status until the worker stored a new check", async () => {
  fetchSlurmStatus
    .mockResolvedValueOnce(status("t1"))
    .mockResolvedValueOnce(status("t1"))
    .mockResolvedValueOnce(status("t1"))
    .mockResolvedValue(status("t2"));
  requestSlurmStatusRefresh.mockResolvedValue({ requested: true });
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();

  fireEvent.click(screen.getByRole("button"));
  await flush();
  expect(requestSlurmStatusRefresh).toHaveBeenCalledTimes(1);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(2);
  await advance(STATUS_REFRESH_POLL_MS);
  await advance(STATUS_REFRESH_POLL_MS);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(4);
  await advance(STATUS_REFRESH_POLL_MS * 3);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(4);
});

test("check now stops reading after the last poll", async () => {
  fetchSlurmStatus.mockResolvedValue(status("t1"));
  requestSlurmStatusRefresh.mockResolvedValue({ requested: true });
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();

  fireEvent.click(screen.getByRole("button"));
  await flush();
  for (let poll = 0; poll < STATUS_REFRESH_MAX_POLLS + 2; poll += 1) {
    await advance(STATUS_REFRESH_POLL_MS);
  }
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(1 + STATUS_REFRESH_MAX_POLLS);
});

test("check now without stored checks reads the status once", async () => {
  fetchSlurmStatus.mockResolvedValue(status("t1", { stored: undefined }));
  requestSlurmStatusRefresh.mockResolvedValue({ requested: false });
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();

  fireEvent.click(screen.getByRole("button"));
  await flush();
  await advance(STATUS_REFRESH_POLL_MS * 3);
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(2);
});

test("a failed check-now request still reads the status", async () => {
  fetchSlurmStatus.mockResolvedValue(status("t1"));
  requestSlurmStatusRefresh.mockRejectedValue(new Error("403"));
  render(<SlurmStatusIndicator onTabChange="Run" />);
  await flush();

  fireEvent.click(screen.getByRole("button"));
  await flush();
  expect(fetchSlurmStatus).toHaveBeenCalledTimes(2);
});
