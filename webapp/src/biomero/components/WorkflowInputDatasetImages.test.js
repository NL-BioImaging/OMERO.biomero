import React from "react";
import { render } from "@testing-library/react";
import WorkflowInput from "./WorkflowInput";
import { useAppContext } from "../../AppContext";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../../apiService", () => ({ fetchPlateImages: jest.fn() }));
jest.mock("./DatasetSelectWithPopover", () => ({ label }) => <div>{label}</div>);

const DATASET_SIZE = 1653;
const TREE_PAGE_SIZE = 200;
const dataset = { index: "dataset-7", id: 7, data: "Large dataset", category: "datasets", childCount: DATASET_SIZE };
const images = Array.from({ length: DATASET_SIZE }, (_, offset) => ({ id: offset + 1, name: `Field ${offset + 1}` }));

// The shared tree loads one page of images when a dataset is expanded.
const expandedTree = () => {
  const firstPage = images.slice(0, TREE_PAGE_SIZE).map((image) => ({
    ...image, index: `image-${image.id}`, data: image.name, category: "images", children: [],
  }));
  return {
    ...Object.fromEntries(firstPage.map((node) => [node.index, node])),
    [dataset.index]: { ...dataset, children: firstPage.map((node) => node.index) },
  };
};

const renderInput = (stateChanges) => {
  const context = {
    updateState: jest.fn(), loadThumbnails: jest.fn(), loadImagesForDataset: jest.fn(), apiLoading: false,
    state: {
      images: [], historicalInputImages: [], inputDatasets: [dataset], omeroFileTreeData: expandedTree(),
      thumbnails: {}, workflowInputState: { activeTab: "list" }, formData: { workflowMode: "images" },
      selectedWorkflow: { name: "cellpose" }, config: {}, user: { active_group_id: 3 }, ...stateChanges,
    },
  };
  useAppContext.mockReturnValue(context);
  render(<WorkflowInput />);
  return context;
};

const lastImagesUpdate = (updateState) =>
  updateState.mock.calls.map(([change]) => change).filter((change) => change?.images).pop()?.images;

test("loads all images of a selected dataset even after the tree loaded its first page", () => {
  const { loadImagesForDataset } = renderInput();

  expect(loadImagesForDataset).toHaveBeenCalledWith({ dataset, group: 3 });
});

test("uses the full image list of a selected dataset, not the tree's first page", () => {
  const { updateState } = renderInput({ inputContainerImages: { [dataset.index]: { images, status: "complete" } } });

  expect(lastImagesUpdate(updateState)).toHaveLength(DATASET_SIZE);
});

test("does not load a dataset again while its images are loaded or loading", () => {
  const { loadImagesForDataset } = renderInput({ inputContainerImages: { [dataset.index]: { images: [], status: "loading" } } });

  expect(loadImagesForDataset).not.toHaveBeenCalled();
});

test("forgets the image list of a dataset that is no longer selected", () => {
  const selectedEntry = { images, status: "complete" };
  const otherEntry = { images: [{ id: 9001, name: "Other" }], status: "complete" };
  const { updateState } = renderInput({
    inputContainerImages: { [dataset.index]: selectedEntry, "dataset-9": otherEntry },
  });

  const pruning = updateState.mock.calls.map(([change]) => change).find((change) => typeof change === "function");
  expect(pruning({ inputContainerImages: { [dataset.index]: selectedEntry, "dataset-9": otherEntry } }))
    .toEqual({ inputContainerImages: { [dataset.index]: selectedEntry } });
});
