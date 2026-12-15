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

const renderPicker = ({ selection = [], ...props } = {}) => {
  const context = {
    state: { omeroFileTreeData: tree, omeroFileTreeSelection: selection },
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
