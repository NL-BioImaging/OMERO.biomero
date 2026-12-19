// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, render, screen } from "@testing-library/react";
import usePolling, { POLL_INTERVAL_MS, useNow } from "./usePolling";

function Harness({ load, active = true }) {
  const reload = usePolling(load, active);
  return <button onClick={reload}>reload</button>;
}
const settle = async () => { await act(async () => { await Promise.resolve(); }); };
const setVisibility = value => {
  Object.defineProperty(document, "visibilityState", { configurable: true, value });
  document.dispatchEvent(new Event("visibilitychange"));
};

beforeEach(() => { jest.useFakeTimers(); setVisibility("visible"); });
afterEach(() => { jest.useRealTimers(); });

test("loads when it becomes active and again one interval after the call settled", async () => {
  const load = jest.fn().mockResolvedValue();
  const { rerender } = render(<Harness load={load} active={false} />);
  expect(load).not.toHaveBeenCalled();
  rerender(<Harness load={load} active />);
  await settle();
  expect(load).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS - 1); });
  expect(load).toHaveBeenCalledTimes(1);
  await act(async () => { jest.advanceTimersByTime(1); });
  expect(load).toHaveBeenCalledTimes(2);
});

test("never overlaps: the next request waits for the previous one to settle", async () => {
  let finish;
  const load = jest.fn(() => new Promise(resolve => { finish = resolve; }));
  render(<Harness load={load} />);
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS * 3); });
  expect(load).toHaveBeenCalledTimes(1);
  await act(async () => { finish(); });
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
  expect(load).toHaveBeenCalledTimes(2);
});

test("keeps polling after a failed request", async () => {
  const load = jest.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue();
  render(<Harness load={load} />);
  await settle();
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
  expect(load).toHaveBeenCalledTimes(2);
});

test("pauses while the document is hidden and refreshes when it is visible again", async () => {
  const load = jest.fn().mockResolvedValue();
  render(<Harness load={load} />);
  await settle();
  setVisibility("hidden");
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS * 3); });
  expect(load).toHaveBeenCalledTimes(1);
  setVisibility("visible");
  await settle();
  expect(load).toHaveBeenCalledTimes(2);
});

test("unmounting aborts the request in flight and stops the timer", async () => {
  let signal;
  const load = jest.fn(received => { signal = received; return Promise.resolve(); });
  const { unmount } = render(<Harness load={load} />);
  await settle();
  unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS * 2); });
  expect(load).toHaveBeenCalledTimes(1);
});

test("the reload function restarts the loop at once", async () => {
  const load = jest.fn().mockResolvedValue();
  render(<Harness load={load} />);
  await settle();
  act(() => { screen.getByText("reload").click(); });
  await settle();
  expect(load).toHaveBeenCalledTimes(2);
});

test("useNow ticks while active", () => {
  const Clock = () => <span>{useNow(true, 1000)}</span>;
  render(<Clock />);
  const before = Number(screen.getByText(/\d+/).textContent);
  act(() => { jest.advanceTimersByTime(5000); });
  expect(Number(screen.getByText(/\d+/).textContent)).toBeGreaterThanOrEqual(before + 5000);
});
