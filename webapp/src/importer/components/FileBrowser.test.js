import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { useAppContext } from "../../AppContext";
import FileBrowser from "./FileBrowser";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));

let context;
const rerenderWithNewState = (view) => {
  // Simulate the context update that a failed load causes (loading flags,
  // error state), which used to retrigger the request.
  context = { ...context, state: { ...context.state, localFileTreeData: { ...context.state.localFileTreeData } } };
  view.rerender(<FileBrowser onSelectCallback={jest.fn()} rootFolder="grpA" />);
};

beforeEach(() => {
  context = {
    state: { localFileTreeData: {}, localFileTreeSelection: [] },
    updateState: jest.fn(),
    loadFolderData: jest.fn().mockResolvedValue(false),
    toaster: { show: jest.fn() },
  };
  useAppContext.mockImplementation(() => context);
});

test("a refused folder is requested once and shows a callout", async () => {
  const view = render(<FileBrowser onSelectCallback={jest.fn()} rootFolder="grpA" />);
  expect(await screen.findByText(
    "This folder is not available for import. Ask your administrator."
  )).toBeInTheDocument();
  for (let i = 0; i < 5; i += 1) rerenderWithNewState(view);
  await waitFor(() => expect(context.loadFolderData).toHaveBeenCalledTimes(1));
  expect(context.loadFolderData).toHaveBeenCalledWith("grpA");
  expect(screen.queryByText("Loading...")).not.toBeInTheDocument();
});

test("another folder is requested again after a failure", async () => {
  const view = render(<FileBrowser onSelectCallback={jest.fn()} rootFolder="grpA" />);
  await screen.findByText(/not available for import/);
  context.loadFolderData.mockResolvedValue(true);
  view.rerender(<FileBrowser onSelectCallback={jest.fn()} rootFolder="grpB" />);
  await waitFor(() => expect(context.loadFolderData).toHaveBeenCalledWith("grpB"));
  expect(screen.queryByText(/not available for import/)).not.toBeInTheDocument();
});

test("a folder that loads is not shown as unavailable", async () => {
  context.loadFolderData.mockResolvedValue(true);
  render(<FileBrowser onSelectCallback={jest.fn()} rootFolder="grpA" />);
  await waitFor(() => expect(context.loadFolderData).toHaveBeenCalledTimes(1));
  expect(screen.queryByText(/not available for import/)).not.toBeInTheDocument();
});
