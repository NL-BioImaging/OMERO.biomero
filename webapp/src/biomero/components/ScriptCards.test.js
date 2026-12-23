import React from "react";
import { render, screen, fireEvent, act, waitFor, cleanup } from "@testing-library/react";
import "@testing-library/jest-dom";
import TabContainer from "./TabContainer";
import { useAppContext } from "../../AppContext";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../../constants", () => ({
  getDjangoConstants: () => ({ user: { isAdmin: false } }),
}));
jest.mock("./UploadButton", () => () => null);
jest.mock("./SearchBar", () => () => null);

global.ResizeObserver = class { observe() {} disconnect() {} };

const script = (id, name = `Script ${id}`) => ({ id, name });
const scripts = [
  {
    name: "Analysis",
    ul: [
      { name: "Open_Group", ul: [script(1), script(2), script(3), script(4)] },
      { name: "Closed_Group", ul: [script(5)] },
    ],
  },
  { name: "Other", ul: [{ name: "Other_Group", ul: [script(6)] }] },
];

let pending;
const mockContext = (extra = {}) => {
  pending = [];
  const fetchScriptDetails = jest.fn(
    (id) => new Promise((resolve) => pending.push({ id, resolve }))
  );
  useAppContext.mockReturnValue({
    state: { scripts },
    fetchScriptDetails,
    scriptProcessor: { available: true, attempt: 0 },
    retryScriptProcessor: jest.fn(),
    openScriptWindow: jest.fn(),
    markSlurmInitExecuted: jest.fn(),
    markSlurmCheckExecuted: jest.fn(),
    needsSlurmInit: () => false,
    needsSlurmCheck: () => false,
    ...extra,
  });
  return fetchScriptDetails;
};
// The detail limiter is shared by the whole page (and these tests): unmount
// and answer everything still open so the next test starts with free slots.
afterEach(async () => {
  cleanup();
  await act(async () => {
    pending.forEach(({ resolve }) => resolve("ok"));
  });
});

const finish = async (index, result = "ok") => {
  const { resolve } = pending[index];
  await act(async () => resolve(result));
};

test("only the cards of the open section of the selected tab ask for details", async () => {
  const fetchScriptDetails = mockContext();
  render(<TabContainer />);
  await waitFor(() => expect(fetchScriptDetails).toHaveBeenCalled());
  const asked = fetchScriptDetails.mock.calls.map(([id]) => id);
  // Not the collapsed section (5) and not the other tab (6)
  expect(asked.every((id) => [1, 2, 3, 4].includes(id))).toBe(true);
});

test("never more than two detail requests are open at a time", async () => {
  const fetchScriptDetails = mockContext();
  render(<TabContainer />);
  await waitFor(() => expect(fetchScriptDetails).toHaveBeenCalledTimes(2));
  expect(pending).toHaveLength(2);
  await finish(0);
  await waitFor(() => expect(fetchScriptDetails).toHaveBeenCalledTimes(3));
  await finish(1);
  await waitFor(() => expect(fetchScriptDetails).toHaveBeenCalledTimes(4));
  expect(fetchScriptDetails.mock.calls.map(([id]) => id)).toEqual([1, 2, 3, 4]);
});

test("a card does not show the error of another request of the page", () => {
  mockContext({ apiError: "Request failed with status code 400", apiLoading: true });
  render(<TabContainer />);
  expect(screen.queryByText(/status code 400/)).not.toBeInTheDocument();
  // The page-wide loading flag is ignored: only the four cards that are
  // waiting for their own details show Loading, the collapsed one keeps its name.
  expect(screen.getAllByText("Loading...")).toHaveLength(4);
  expect(screen.getByText("Script 5")).toBeInTheDocument();
});

test("a failed card shows its own message, the others are unaffected", async () => {
  const fetchScriptDetails = mockContext();
  render(<TabContainer />);
  await waitFor(() => expect(fetchScriptDetails).toHaveBeenCalledTimes(2));
  await finish(0, "error");
  expect(screen.getAllByText(/Could not load the details of this script/)).toHaveLength(1);
});

test("no processor: one notice with Retry, no further requests", () => {
  const retryScriptProcessor = jest.fn();
  const fetchScriptDetails = mockContext({
    scriptProcessor: { available: false, attempt: 0 },
    retryScriptProcessor,
  });
  render(<TabContainer />);
  expect(screen.getAllByText(/No script processor is available/)).toHaveLength(1);
  expect(fetchScriptDetails).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
  expect(retryScriptProcessor).toHaveBeenCalledTimes(1);
});

test("no notice while the processor is available", () => {
  mockContext();
  render(<TabContainer />);
  expect(screen.queryByText(/No script processor is available/)).not.toBeInTheDocument();
});

test("a section the user opened stays open while the loaded details replace the script list", async () => {
  const fetchScriptDetails = mockContext();
  const view = render(<TabContainer />);
  await waitFor(() => expect(fetchScriptDetails).toHaveBeenCalled());
  const toggle = () => screen.getAllByRole("button", { name: /section/ })[1];
  fireEvent.click(toggle());
  // Blueprint labels the caret of an open section "collapse section"
  expect(toggle()).toHaveAttribute("aria-label", "collapse section");
  // A details answer replaces state.scripts with new objects
  const updated = JSON.parse(JSON.stringify(scripts));
  useAppContext.mockReturnValue({ ...useAppContext(), state: { scripts: updated } });
  view.rerender(<TabContainer />);
  expect(toggle()).toHaveAttribute("aria-label", "collapse section");
});
