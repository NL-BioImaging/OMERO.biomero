// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import LogExcerpt from "./LogExcerpt";

const settle = async () => { await act(async () => { await Promise.resolve(); }); };
const open = async () => { userEvent.click(screen.getByRole("button", { name: "Worker log" })); await settle(); };

test("reads the log only when it is opened, and shows it as plain text", async () => {
  const load = jest.fn().mockResolvedValue({ available: true, files: [{ name: "biomero.log", text: "<b>bold</b> line", truncated: true }] });
  render(<LogExcerpt load={load} title="Worker log" />);
  expect(load).not.toHaveBeenCalled();
  await open();
  expect(load).toHaveBeenCalledTimes(1);
  expect(screen.getByText("<b>bold</b> line")).toBeInTheDocument();
  expect(screen.getByText("Showing the end of the file; earlier lines are left out.")).toBeInTheDocument();
  // Closing and opening again does not read it a second time.
  await open();
  await open();
  expect(load).toHaveBeenCalledTimes(1);
});

test("says what was searched, and that a limited search found nothing, instead of claiming nothing was logged", async () => {
  const searched = "2026-12-18 09:55 to 2026-12-18 10:35 UTC";
  const load = jest.fn().mockResolvedValue({ available: true, files: [
    { name: "biomero.log", text: "a line", truncated: true, limited: false, searched }] });
  const { unmount } = render(<LogExcerpt load={load} title="Worker log" />);
  await open();
  expect(screen.getByText(`Searched ${searched}. Showing only the last lines found.`)).toBeInTheDocument();
  unmount();
  render(<LogExcerpt title="Worker log" load={jest.fn().mockResolvedValue({ available: true, files: [
    { name: "biomero.log", text: "", truncated: false, limited: true, searched }] })} />);
  await open();
  expect(screen.getByText("No lines for this run in the searched part of the log.")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing was logged/)).not.toBeInTheDocument();
});

test("says when the deployment provides no logs", async () => {
  render(<LogExcerpt load={jest.fn().mockResolvedValue({ available: false, files: [] })} title="Worker log" />);
  await open();
  expect(screen.getByText("Logs are not available on this deployment.")).toBeInTheDocument();
});

test("says when nothing was logged, and when the read fails", async () => {
  const load = jest.fn().mockResolvedValueOnce({ available: true, files: [{ name: "biomero.log", text: "", truncated: false }] });
  const { unmount } = render(<LogExcerpt load={load} title="Worker log" />);
  await open();
  expect(screen.getByText(/Nothing was logged/)).toBeInTheDocument();
  unmount();
  render(<LogExcerpt load={jest.fn().mockRejectedValue(new Error("503"))} title="Worker log" />);
  await open();
  expect(screen.getByText(/The log could not be read/)).toBeInTheDocument();
});
