// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import DateFilterControl from "./DateFilterControl";
import { createDateFilter } from "../dateFilters";

test("offers the presets and keeps the chosen preset name", async () => {
  const onChange = jest.fn();
  render(<DateFilterControl value={createDateFilter("last_30_days")} onChange={onChange} />);

  userEvent.click(screen.getByRole("button", { name: "Last 30 days" }));
  for (const label of ["Today", "Yesterday", "Last week", "Last 7 days", "Last month", "All time"]) {
    expect(await screen.findByRole("menuitem", { name: label })).toBeInTheDocument();
  }
  userEvent.click(screen.getByRole("menuitem", { name: "Today" }));
  expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ preset: "today", dateMode: "include" }));
});

test("excludes the selected preset instead of including it", async () => {
  const onChange = jest.fn();
  render(<DateFilterControl value={createDateFilter("last_7_days")} onChange={onChange} />);
  userEvent.click(screen.getByRole("button", { name: "Last 7 days" }));
  userEvent.click(await screen.findByRole("checkbox", { name: /exclude/i }));
  expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ preset: "last_7_days", dateMode: "exclude" }));
});

test("a custom range is sent as ISO times and can be cleared", async () => {
  const onChange = jest.fn();
  const range = createDateFilter("custom", "include", "2026-12-01", "2026-12-03");
  render(<DateFilterControl value={range} onChange={onChange} />);
  expect(screen.getByRole("button", { name: /2026-12-01/ })).toBeInTheDocument();
  expect(range.dateFrom).toMatch(/Z$/);
  userEvent.click(screen.getByRole("button", { name: /2026-12-01/ }));
  userEvent.click(await screen.findByRole("button", { name: /clear/i }));
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ preset: "all", dateFrom: null, dateTo: null }));
});

test("a preset does not select days in the calendar, so picking a day cannot snap the month back", async () => {
  render(<DateFilterControl value={createDateFilter("last_30_days")} onChange={jest.fn()} />);
  userEvent.click(screen.getByRole("button", { name: "Last 30 days" }));
  await screen.findByRole("menuitem", { name: "Today" });
  expect(screen.queryAllByRole("gridcell", { selected: true })).toHaveLength(0);
});

test("a custom range is selected in the calendar", async () => {
  const range = createDateFilter("custom", "include", "2026-12-01", "2026-12-03");
  render(<DateFilterControl value={range} onChange={jest.fn()} />);
  userEvent.click(screen.getByRole("button", { name: /2026-12-01/ }));
  await screen.findByRole("menuitem", { name: "Today" });
  expect(screen.queryAllByRole("gridcell", { selected: true }).length).toBeGreaterThan(0);
});
