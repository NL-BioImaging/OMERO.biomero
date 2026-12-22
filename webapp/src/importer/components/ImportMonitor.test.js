// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ImportMonitor from "./ImportMonitor";
import { fetchImportHistory, fetchImportHistoryDetail, fetchImportHistoryLog } from "../../apiService";
import { POLL_INTERVAL_MS } from "../../shared/usePolling";

jest.mock("../../apiService", () => ({
  fetchImportHistory: jest.fn(), fetchImportHistoryDetail: jest.fn(), fetchImportHistoryLog: jest.fn(),
}));

const UUID = "11111111-2222-3333-4444-555555555555";
const order = (overrides = {}) => ({
  uuid: UUID, stage: "Import Completed", destination: { type: "dataset", id: 7 }, destination_type: "Dataset",
  destination_id: "7", first_file: "a.tif", file_count: 3, user_name: "alice", group_name: "lab",
  started: "2026-12-01T10:00:00Z", updated: "2026-12-01T10:03:00Z", origin: "import", ...overrides,
});
const page = (imports, extra = {}) => ({ imports, total: imports.length, has_more: false, offset: 0, ...extra });
const settle = async () => { await act(async () => { await Promise.resolve(); }); };
const lastParams = () => fetchImportHistory.mock.calls[fetchImportHistory.mock.calls.length - 1][0];

beforeEach(() => {
  jest.useFakeTimers();
  fetchImportHistory.mockReset();
  fetchImportHistoryDetail.mockReset();
  fetchImportHistoryLog.mockReset();
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
});
afterEach(() => { jest.useRealTimers(); });

test("shows a completed and a failed import with a tinted row, the stage text and links", async () => {
  fetchImportHistory.mockResolvedValue(page([
    order(),
    order({ uuid: "99999999-2222-3333-4444-555555555555", stage: "Import Failed", first_file: "b.tif", file_count: 1,
      destination: null, destination_type: "Folder", destination_id: "x" }),
  ]));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  const completed = screen.getByRole("row", { name: /Import Completed/ });
  const failed = screen.getByRole("row", { name: /Import Failed/ });
  expect(completed).toHaveClass("bg-green-50");
  expect(failed).toHaveClass("bg-red-50");
  expect(screen.getByRole("link", { name: "11111111" })).toHaveAttribute("href",
    `/webclient/search/?search_query=${encodeURIComponent(`"${UUID}"`)}`);
  expect(screen.getByRole("link", { name: "Dataset 7" })).toHaveAttribute("href", "/webclient/?show=dataset-7");
  expect(screen.getByText("+2")).toBeInTheDocument();
  // A destination type the web client cannot show is text, not a link.
  expect(screen.queryByRole("link", { name: "Folder x" })).not.toBeInTheDocument();
  expect(screen.getByText("Folder x")).toBeInTheDocument();
});

test("asks for the last 30 days of the selected group and the member's own imports", async () => {
  fetchImportHistory.mockResolvedValue(page([order()]));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  expect(screen.getByRole("button", { name: "Last 30 days" })).toBeInTheDocument();
  const params = lastParams();
  expect(params).toMatchObject({ offset: 0, group: "current", scope: "mine", date_mode: "include" });
  expect(Date.parse(params.date_to) - Date.parse(params.date_from)).toBe(30 * 24 * 3600 * 1000);
  expect(screen.queryByRole("checkbox", { name: "All users" })).not.toBeInTheDocument();
});

test("does not load while its tab is closed and loads when it opens", async () => {
  fetchImportHistory.mockResolvedValue(page([order()]));
  const { rerender } = render(<ImportMonitor active={false} isAdmin={false} />);
  await settle();
  expect(fetchImportHistory).not.toHaveBeenCalled();
  rerender(<ImportMonitor active isAdmin={false} />);
  await settle();
  expect(fetchImportHistory).toHaveBeenCalledTimes(1);
});

test("an empty result explains itself and a first failure can be retried", async () => {
  fetchImportHistory.mockRejectedValueOnce(new Error("offline")).mockResolvedValue(page([]));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  expect(screen.getByText(/Could not load the list/)).toBeInTheDocument();
  userEvent.click(screen.getByRole("button", { name: /Retry/ }));
  await settle();
  expect(screen.getByText("Nothing found")).toBeInTheDocument();
});

test("a failed refresh keeps the rows and warns", async () => {
  fetchImportHistory.mockResolvedValueOnce(page([order()])).mockRejectedValue(new Error("offline"));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
  expect(screen.getByRole("status")).toHaveTextContent("could not be refreshed");
  expect(screen.getByText("a.tif")).toBeInTheDocument();
});

test("paging returns to the first page when a filter changes", async () => {
  fetchImportHistory.mockResolvedValue(page([order()], { has_more: true, total: 40 }));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: "Next page" }));
  await settle();
  expect(lastParams().offset).toBe(20);
  userEvent.click(screen.getByRole("checkbox", { name: "All my groups" }));
  await settle();
  expect(lastParams()).toMatchObject({ offset: 0, group: "all" });
});

test("search waits for the typing to pause", async () => {
  fetchImportHistory.mockResolvedValue(page([order()]));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  const calls = fetchImportHistory.mock.calls.length;
  fireEvent.change(screen.getByRole("textbox", { name: "Search file or ID" }), { target: { value: "plate" } });
  expect(fetchImportHistory).toHaveBeenCalledTimes(calls);
  await act(async () => { jest.advanceTimersByTime(300); });
  expect(lastParams().q).toBe("plate");
});

test("only an administrator can switch to all users, and the page then shows who", async () => {
  fetchImportHistory.mockResolvedValue(page([order()]));
  render(<ImportMonitor active isAdmin />);
  await settle();
  expect(screen.queryByRole("columnheader", { name: /^User/ })).not.toBeInTheDocument();
  userEvent.click(screen.getByRole("checkbox", { name: "All users" }));
  await settle();
  expect(lastParams().scope).toBe("all");
  expect(screen.getByRole("columnheader", { name: /^User/ })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /^Group/ })).toBeInTheDocument();
});

test("a member gets the summary of a failed import and no Details when no recorded text came", async () => {
  fetchImportHistory.mockResolvedValue(page([order({ stage: "Import Failed" })]));
  fetchImportHistoryDetail.mockResolvedValue({
    ...order({ stage: "Import Failed" }), failure: null, failure_reason: "preprocessing_failed",
    stages: [{ stage: "Import Failed", timestamp: "2026-12-01T10:03:00Z" }], files: [], preprocessing: null,
  });
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of import 11111111/ }));
  await settle();
  expect(screen.getByText("The file could not be prepared for import.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Details" })).not.toBeInTheDocument();
});

test("a failed import without a reason code shows the generic summary", async () => {
  fetchImportHistory.mockResolvedValue(page([order({ stage: "Import Failed" })]));
  fetchImportHistoryDetail.mockResolvedValue({
    ...order({ stage: "Import Failed" }), failure: null, failure_reason: null,
    stages: [{ stage: "Import Failed", timestamp: "2026-12-01T10:03:00Z" }], files: [], preprocessing: null,
  });
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of import 11111111/ }));
  await settle();
  expect(screen.getByText("The import did not complete.")).toBeInTheDocument();
  expect(screen.getByText(/send the import ID to your administrator/)).toBeInTheDocument();
});

test("a failed import opens with a plain summary and keeps the raw text (sent to administrators) folded", async () => {
  fetchImportHistory.mockResolvedValue(page([order({ stage: "Import Failed" })]));
  fetchImportHistoryDetail.mockResolvedValue({
    ...order({ stage: "Import Failed" }), failure: "Preprocessing failed. See container logs for details.",
    failure_reason: "preprocessing_failed",
    stages: [{ stage: "Import Pending", timestamp: "2026-12-01T10:00:00Z" }, { stage: "Import Failed", timestamp: "2026-12-01T10:03:00Z" }],
    files: [{ name: "a.tif", target: { type: "image", id: 501 } }, { name: "b.tif", target: null }], preprocessing: "converter:1",
  });
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of import 11111111/ }));
  await settle();
  expect(fetchImportHistoryDetail).toHaveBeenCalledWith(UUID, expect.any(AbortSignal));
  expect(screen.getByText("The file could not be prepared for import.")).toBeInTheDocument();
  expect(screen.getByText(/What you can do/)).toBeInTheDocument();
  const rawText = "Preprocessing failed. See container logs for details.";
  expect(screen.queryByText(rawText)).not.toBeInTheDocument();
  userEvent.click(screen.getByRole("button", { name: "Details" }));
  expect(screen.getByText(rawText)).toBeVisible();
  expect(screen.getByRole("link", { name: "a.tif" })).toHaveAttribute("href", "/webclient/?show=image-501");
  // A file that was not resolved links to the search for this import.
  expect(screen.getByRole("link", { name: "b.tif" })).toHaveAttribute("href", expect.stringContaining("search_query"));
  expect(screen.getByText("converter:1")).toBeInTheDocument();
});

test("an import that cannot be opened says so", async () => {
  fetchImportHistory.mockResolvedValue(page([order()]));
  fetchImportHistoryDetail.mockRejectedValue(new Error("404"));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of import/ }));
  await settle();
  expect(screen.getByText(/Could not load this import/)).toBeInTheDocument();
});

test("a page left open resolves the date preset again on every refresh", async () => {
  jest.setSystemTime(new Date("2026-12-01T12:00:00Z"));
  fetchImportHistory.mockResolvedValue(page([order()]));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  const first = lastParams();
  expect(first).not.toHaveProperty("date_preset");
  jest.setSystemTime(new Date("2026-12-03T12:00:00Z"));
  await act(async () => { jest.advanceTimersByTime(POLL_INTERVAL_MS); });
  expect(Date.parse(lastParams().date_to)).toBeGreaterThan(Date.parse(first.date_to));
});

test("when the request for a changed filter fails, the old rows are not shown under the new filter", async () => {
  fetchImportHistory.mockResolvedValueOnce(page([order()])).mockRejectedValue(new Error("offline"));
  render(<ImportMonitor active isAdmin={false} />);
  await settle();
  expect(screen.getByText("a.tif")).toBeInTheDocument();
  userEvent.click(screen.getByRole("checkbox", { name: "All my groups" }));
  await settle();
  expect(screen.queryByText("a.tif")).not.toBeInTheDocument();
  expect(screen.getByText(/Could not load the list/)).toBeInTheDocument();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

test("the importer log of an import is offered to administrators only", async () => {
  fetchImportHistory.mockResolvedValue(page([order({ stage: "Import Failed" })]));
  fetchImportHistoryDetail.mockResolvedValue({
    ...order({ stage: "Import Failed" }), failure: "Failed", stages: [], files: [], preprocessing: null,
  });
  fetchImportHistoryLog.mockResolvedValue({ available: true, files: [{ name: `cli.${UUID}.errs`, text: "converter said no", truncated: false }] });
  const { unmount } = render(<ImportMonitor active isAdmin={false} />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of import 11111111/ }));
  await settle();
  expect(screen.queryByRole("button", { name: "Importer log" })).not.toBeInTheDocument();
  unmount();
  render(<ImportMonitor active isAdmin />);
  await settle();
  userEvent.click(screen.getByRole("button", { name: /Details of import 11111111/ }));
  await settle();
  expect(fetchImportHistoryLog).not.toHaveBeenCalled();
  userEvent.click(screen.getByRole("button", { name: "Importer log" }));
  await settle();
  expect(fetchImportHistoryLog).toHaveBeenCalledWith(UUID, expect.any(AbortSignal));
  expect(screen.getByText("converter said no")).toBeInTheDocument();
});
