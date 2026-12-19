import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import DatasetSelectWithPopover from "./DatasetSelectWithPopover";
import { useAppContext } from "../../AppContext";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../../shared/components/OmeroDataBrowser", () => ({ onSelectCallback }) => (
  <div>
    <button type="button" onClick={() => onSelectCallback({ id: "dataset-54" })}>Dataset node</button>
    <button type="button" onClick={() => onSelectCallback({ id: "image-3207" })}>Image node</button>
  </div>
));

const tree = {
  "dataset-54": { index: "dataset-54", id: 54, data: "Workshop cells", category: "datasets", children: ["image-3207"] },
  "image-3207": { index: "image-3207", id: 3207, data: "cells.tif", category: "images", children: [] },
};

const renderPicker = ({ selection = [], treeData = tree, ...props } = {}) => {
  const context = {
    state: { omeroFileTreeData: treeData, omeroFileTreeSelection: selection },
    updateState: jest.fn(),
    toaster: { show: jest.fn() },
    loadOmeroTreeData: jest.fn(),
    apiLoading: false,
  };
  useAppContext.mockReturnValue(context);
  render(
    <DatasetSelectWithPopover
      value={[]}
      onChange={jest.fn()}
      buttonText="Select Datasets or Plates"
      allowedCategories={["datasets", "plates"]}
      {...props}
    />
  );
  fireEvent.click(screen.getByRole("button", { name: "Select Datasets or Plates" }));
  return context;
};

test("clicking an image inside a dataset selects that dataset and says where images are chosen", () => {
  const { updateState, toaster } = renderPicker({ selectContainerOfImage: true });

  fireEvent.click(screen.getByRole("button", { name: "Image node" }));

  expect(updateState).toHaveBeenCalledWith({ omeroFileTreeSelection: ["dataset-54"] });
  expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({
    intent: "primary",
    message: 'Selected dataset "Workshop cells". Confirm with Use selection, then choose single images in the image list.',
  }));
});

test("clicking an image inside an already selected dataset keeps the dataset selected", () => {
  const { updateState, toaster } = renderPicker({ selectContainerOfImage: true, selection: ["dataset-54"] });

  fireEvent.click(screen.getByRole("button", { name: "Image node" }));

  expect(updateState).not.toHaveBeenCalled();
  expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ intent: "primary" }));
});

test("without container selection an image click warns instead of highlighting the image", () => {
  const { updateState, toaster } = renderPicker();

  fireEvent.click(screen.getByRole("button", { name: "Image node" }));

  expect(updateState).not.toHaveBeenCalled();
  expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({
    intent: "warning",
    message: "Single images cannot be selected here. Select the dataset or plate that contains them.",
  }));
});

test("shows the instruction, the current selection and a labelled confirm button", () => {
  renderPicker({ selectionHint: "Click a dataset to select it.", selection: ["dataset-54"] });

  expect(screen.getByText("Click a dataset to select it.")).toBeInTheDocument();
  expect(screen.getByText("Selected: Workshop cells")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Use selection" })).toBeEnabled();
});

test("says nothing is selected before a dataset is clicked", () => {
  renderPicker();

  expect(screen.getByText("Nothing selected yet")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Use selection" })).toBeDisabled();
});

test("clicking a dataset adds it to the selection", () => {
  const { updateState } = renderPicker({ selection: ["plate-9"] });

  fireEvent.click(screen.getByRole("button", { name: "Dataset node" }));

  expect(updateState).toHaveBeenCalledWith({ omeroFileTreeSelection: ["plate-9", "dataset-54"] });
});

test("clicking a selected dataset deselects it", () => {
  const { updateState } = renderPicker({ selection: ["dataset-54", "plate-9"] });

  fireEvent.click(screen.getByRole("button", { name: "Dataset node" }));

  expect(updateState).toHaveBeenCalledWith({ omeroFileTreeSelection: ["plate-9"] });
});

test("an image click adds its dataset to an existing multi-selection", () => {
  const { updateState } = renderPicker({ selectContainerOfImage: true, selection: ["plate-9"] });

  fireEvent.click(screen.getByRole("button", { name: "Image node" }));

  expect(updateState).toHaveBeenCalledWith({ omeroFileTreeSelection: ["plate-9", "dataset-54"] });
});

test("an image click never selects a container that is not allowed here", () => {
  const screenTree = {
    "screen-3": { index: "screen-3", id: 3, data: "Screen", category: "screens", children: ["image-3207"] },
    "image-3207": tree["image-3207"],
  };
  const { updateState, toaster } = renderPicker({ selectContainerOfImage: true, treeData: screenTree });

  fireEvent.click(screen.getByRole("button", { name: "Image node" }));

  expect(updateState).not.toHaveBeenCalled();
  expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ intent: "warning" }));
});

test("an image linked to two datasets keeps the dataset that is already selected", () => {
  const twoDatasets = {
    "dataset-12": { index: "dataset-12", id: 12, data: "Raw", category: "datasets", children: ["image-3207"] },
    ...tree,
  };
  const { updateState, toaster } = renderPicker({ selectContainerOfImage: true, treeData: twoDatasets, selection: ["dataset-54"] });

  fireEvent.click(screen.getByRole("button", { name: "Image node" }));

  expect(updateState).not.toHaveBeenCalled();
  expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({
    message: expect.stringContaining('"Workshop cells"'),
  }));
});

test("a plate input picker says datasets cannot be selected without calling it an output", () => {
  const { updateState, toaster } = renderPicker({ allowedCategories: ["plates"] });

  fireEvent.click(screen.getByRole("button", { name: "Dataset node" }));

  expect(updateState).not.toHaveBeenCalled();
  expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({
    intent: "warning",
    message: "Datasets cannot be selected here. Select a plate.",
  }));
});

test("reopening shows the confirmed containers selected", () => {
  const { updateState } = renderPicker({ confirmedItems: [{ index: "dataset-54", data: "Workshop cells" }] });

  expect(updateState).toHaveBeenCalledWith({ omeroFileTreeSelection: ["dataset-54"] });
});

test("names a confirmed container that is no longer in the tree", () => {
  renderPicker({ treeData: {}, selection: ["dataset-99"], confirmedItems: [{ index: "dataset-99", data: "Moved away" }] });

  expect(screen.getByText("Selected: Moved away")).toBeInTheDocument();
});

test("without confirmed items opening keeps the selection as it is", () => {
  const { updateState } = renderPicker();

  expect(updateState).not.toHaveBeenCalled();
});
