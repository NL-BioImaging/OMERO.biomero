import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import "@testing-library/jest-dom";
import RunPanel from "./RunPanel";
import { useAppContext } from "../../AppContext";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../../apiService", () => ({ fetchWorkflowHistory: jest.fn(), fetchWorkflowHistoryDetail: jest.fn() }));

let mockOnApply;
jest.mock("./PreviousRuns", () => (props) => { mockOnApply = props.onApply; return null; });

global.ResizeObserver = class { observe() {} disconnect() {} };

const workflows = [
  { name: "cellpose", description: "Segment cells", metadata: {} },
  { name: "stardist", description: "Segment nuclei", metadata: {} },
];
const versions = {
  cellpose: { latest_version: "v1.2", available_versions: ["v1.1", "v1.2"] },
  stardist: { latest_version: "", available_versions: [] },
};

const mockState = (extra = {}) => {
  const updateState = jest.fn();
  const value = {
    state: { workflows, user: { active_group_id: 2 }, formData: {}, config: { UI: {} }, ...extra },
    updateState,
    runWorkflowData: jest.fn(),
  };
  useAppContext.mockReturnValue(value);
  return updateState;
};

// A click on the title bubbles to the card
const card = (title) => screen.getByRole("heading", { name: title });
const clickedWorkflow = (updateState) =>
  updateState.mock.calls.find(([update]) => update && update.selectedWorkflow);

test("cards are drawn with a Checking tag while the Slurm status is pending, and do not open", () => {
  const updateState = mockState({ slurmStatus: undefined });
  render(<RunPanel />);
  expect(screen.getByRole("heading", { name: "Cellpose" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Stardist" })).toBeInTheDocument();
  expect(screen.getAllByText("Checking")).toHaveLength(2);
  expect(screen.queryByText("Checking workflow availability...")).not.toBeInTheDocument();
  fireEvent.click(card("Cellpose"));
  expect(clickedWorkflow(updateState)).toBeUndefined();
});

test("online: version tag opens the workflow, a workflow without a version is Not Available", () => {
  const updateState = mockState({ slurmStatus: "online", workflowVersions: versions });
  render(<RunPanel />);
  expect(screen.getByText("v1.2")).toBeInTheDocument();
  expect(screen.getByText("Not Available")).toBeInTheDocument();
  expect(screen.queryByText("Checking")).not.toBeInTheDocument();
  fireEvent.click(card("Stardist"));
  expect(clickedWorkflow(updateState)).toBeUndefined();
  fireEvent.click(card("Cellpose"));
  expect(clickedWorkflow(updateState)[0].selectedWorkflow.name).toBe("cellpose");
});

test.each(["offline", "unknown", "error"])("%s: every card is Offline and none opens", (status) => {
  const updateState = mockState({ slurmStatus: status, workflowVersions: versions });
  render(<RunPanel />);
  expect(screen.getAllByText("Offline")).toHaveLength(2);
  fireEvent.click(card("Cellpose"));
  expect(clickedWorkflow(updateState)).toBeUndefined();
});

test("the cards get their version tags when the status answer arrives", () => {
  const updateState = mockState({ slurmStatus: undefined });
  const { rerender } = render(<RunPanel />);
  expect(screen.getAllByText("Checking")).toHaveLength(2);
  fireEvent.click(card("Cellpose"));
  expect(clickedWorkflow(updateState)).toBeUndefined();
  const answered = mockState({ slurmStatus: "online", workflowVersions: versions });
  rerender(<RunPanel />);
  expect(screen.queryByText("Checking")).not.toBeInTheDocument();
  expect(screen.getByText("v1.2")).toBeInTheDocument();
  fireEvent.click(card("Cellpose"));
  expect(clickedWorkflow(answered)[0].selectedWorkflow.name).toBe("cellpose");
});

test("workflows not loaded yet show Loading workflows", () => {
  mockState({ workflows: undefined, slurmStatus: undefined });
  render(<RunPanel />);
  expect(screen.getByText("Loading workflows...")).toBeInTheDocument();
});

test("no workflows in the tab shows No workflows found without waiting for the status", () => {
  mockState({ workflows: [], slurmStatus: undefined });
  render(<RunPanel />);
  expect(screen.getByText("No workflows found")).toBeInTheDocument();
  expect(screen.queryByText("Checking workflow availability...")).not.toBeInTheDocument();
});

const withFailed = [
  { name: "cellpose", description: "Segment cells", metadata: {} },
  { name: "broken", description: "Repository not found", metadata: null,
    metadataError: "Repository not found" },
];

test("a workflow whose descriptor failed is tagged, explained and does not open; the others do", () => {
  const updateState = mockState({ workflows: withFailed, slurmStatus: "online",
    workflowVersions: { ...versions, broken: { latest_version: "v1", available_versions: ["v1"] } } });
  render(<RunPanel />);
  expect(screen.getByText("Description unavailable")).toBeInTheDocument();
  expect(screen.getByText("Repository not found")).toBeInTheDocument();
  expect(screen.getByText("v1.2")).toBeInTheDocument();
  fireEvent.click(card("Broken"));
  expect(clickedWorkflow(updateState)).toBeUndefined();
  fireEvent.click(card("Cellpose"));
  expect(clickedWorkflow(updateState)[0].selectedWorkflow.name).toBe("cellpose");
});

test("a failed descriptor wins over Checking and Offline", () => {
  mockState({ workflows: withFailed, slurmStatus: undefined });
  const { unmount } = render(<RunPanel />);
  expect(screen.getByText("Description unavailable")).toBeInTheDocument();
  expect(screen.getAllByText("Checking")).toHaveLength(1);
  unmount();
  mockState({ workflows: withFailed, slurmStatus: "offline" });
  render(<RunPanel />);
  expect(screen.getByText("Description unavailable")).toBeInTheDocument();
  expect(screen.getAllByText("Offline")).toHaveLength(1);
});

test("a failed list request shows the error instead of the spinner", () => {
  mockState({ workflows: undefined, workflowsError: "OMERO is down" });
  render(<RunPanel />);
  expect(screen.getByText("OMERO is down")).toBeInTheDocument();
  expect(screen.queryByText("Loading workflows...")).not.toBeInTheDocument();
});

test("reusing a run of a workflow whose descriptor failed gives a message instead of throwing in the form", () => {
  const updateState = mockState({ workflows: withFailed, slurmStatus: "online" });
  render(<RunPanel />);
  fireEvent.click(screen.getByRole("tab", { name: /Previous runs/ }));
  expect(() => mockOnApply({ workflow_name: "broken", inputs: [] }, null))
    .toThrow("description could not be loaded, so the run cannot be reused now");
  expect(clickedWorkflow(updateState)).toBeUndefined();
});
