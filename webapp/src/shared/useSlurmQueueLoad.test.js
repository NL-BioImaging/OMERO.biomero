// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import useSlurmQueueLoad, { QUEUE_LOAD_ERROR, QUEUE_LOAD_REFRESH_MS } from "./useSlurmQueueLoad";
import { fetchSlurmQueueLoad } from "../apiService";

jest.mock("../apiService", () => ({ fetchSlurmQueueLoad: jest.fn() }));

function Probe() {
  const { queueLoad, error } = useSlurmQueueLoad();
  return <><span>{queueLoad ? queueLoad.checked_at : "none"}</span><span>{error}</span></>;
}
const load = checkedAt => ({ enabled: true, available: true, checked_at: checkedAt, cpu: null, gpu: null });
const settle = async () => { await act(async () => { await Promise.resolve(); }); };
const setVisibility = value => {
  Object.defineProperty(document, "visibilityState", { configurable: true, value });
  fireEvent(document, new Event("visibilitychange"));
};

beforeEach(() => {
  jest.useFakeTimers();
  fetchSlurmQueueLoad.mockReset();
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
});
afterEach(() => { jest.useRealTimers(); });

test("refreshes once per interval after each request settles", async () => {
  fetchSlurmQueueLoad.mockResolvedValueOnce(load("first")).mockResolvedValueOnce(load("second"));
  render(<Probe />);
  await settle();
  expect(screen.getByText("first")).toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(QUEUE_LOAD_REFRESH_MS - 1); });
  expect(fetchSlurmQueueLoad).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1); });
  expect(screen.getByText("second")).toBeInTheDocument();
  expect(fetchSlurmQueueLoad).toHaveBeenCalledWith(expect.any(AbortSignal));
});

test("a failed refresh keeps the last load and reports the error", async () => {
  fetchSlurmQueueLoad.mockResolvedValueOnce(load("first")).mockRejectedValueOnce(new Error("offline"));
  render(<Probe />);
  await settle();
  await act(async () => { jest.advanceTimersByTime(QUEUE_LOAD_REFRESH_MS); });
  expect(screen.getByText("first")).toBeInTheDocument();
  expect(screen.getByText(QUEUE_LOAD_ERROR)).toBeInTheDocument();
});

test("stops polling when the administrator has not enabled it", async () => {
  fetchSlurmQueueLoad.mockResolvedValue({ enabled: false });
  render(<Probe />);
  await settle();
  await act(async () => { jest.advanceTimersByTime(3 * QUEUE_LOAD_REFRESH_MS); });
  setVisibility("visible");
  await settle();
  expect(fetchSlurmQueueLoad).toHaveBeenCalledTimes(1);
});

test("pauses while the page is hidden and refreshes when it is shown again", async () => {
  fetchSlurmQueueLoad.mockResolvedValue(load("first"));
  render(<Probe />);
  await settle();
  setVisibility("hidden");
  await act(async () => { jest.advanceTimersByTime(3 * QUEUE_LOAD_REFRESH_MS); });
  expect(fetchSlurmQueueLoad).toHaveBeenCalledTimes(1);
  setVisibility("visible");
  await settle();
  expect(fetchSlurmQueueLoad).toHaveBeenCalledTimes(2);
});

test("a request that ends while the page is hidden does not schedule another", async () => {
  let finish;
  fetchSlurmQueueLoad.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  render(<Probe />);
  setVisibility("hidden");
  await act(async () => { finish(load("first")); });
  await act(async () => { jest.advanceTimersByTime(3 * QUEUE_LOAD_REFRESH_MS); });
  expect(fetchSlurmQueueLoad).toHaveBeenCalledTimes(1);
});

test("unmounting aborts the request and stops polling", async () => {
  fetchSlurmQueueLoad.mockImplementation(() => new Promise(() => {}));
  const view = render(<Probe />);
  const signal = fetchSlurmQueueLoad.mock.calls[0][0];
  view.unmount();
  expect(signal.aborted).toBe(true);
  act(() => { jest.advanceTimersByTime(QUEUE_LOAD_REFRESH_MS); });
  expect(fetchSlurmQueueLoad).toHaveBeenCalledTimes(1);
});
