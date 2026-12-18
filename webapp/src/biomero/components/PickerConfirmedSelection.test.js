// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, render } from "@testing-library/react";
import WorkflowInput from "./WorkflowInput";
import WorkflowOutput from "./WorkflowOutput";
import PlateWorkflowInput from "./plate/PlateWorkflowInput";
import DatasetSelectWithPopover from "./DatasetSelectWithPopover";
import { useAppContext } from "../../AppContext";
import { fetchPlatesData } from "../../apiService";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../../apiService", () => ({ fetchPlateImages: jest.fn(), fetchPlatesData: jest.fn() }));
jest.mock("./DatasetSelectWithPopover", () => ({
  __esModule: true,
  default: jest.fn(() => null),
  CONFIRM_SELECTION_LABEL: "Use selection",
}));

const node = (category, id, data) => ({ index: `${category}-${id}`, id, data, category: `${category}s`, children: [] });
const [datasetA, datasetB, datasetC] = [node("dataset", 1, "A"), node("dataset", 2, "B"), node("dataset", 3, "C")];

const renderWith = (Component, state) => {
  const context = { updateState: jest.fn(), loadThumbnails: jest.fn(), loadImagesForDataset: jest.fn(), state };
  useAppContext.mockReturnValue(context);
  render(<Component />);
  const picker = DatasetSelectWithPopover.mock.calls.pop()[0];
  return { picker, updateState: context.updateState };
};

const imageInputState = (treeNodes) => ({
  images: [], historicalInputImages: [], inputDatasets: [datasetA, datasetB],
  omeroFileTreeData: Object.fromEntries(treeNodes.map((item) => [item.index, item])),
  thumbnails: {}, workflowInputState: {}, formData: { workflowMode: "images" },
  selectedWorkflow: { name: "cellpose" }, config: {}, user: { active_group_id: 3 },
});

const lastInputDatasets = (updateState) =>
  updateState.mock.calls.map(([change]) => change?.inputDatasets).filter(Boolean).pop();

test("image input offers its confirmed datasets and a tree confirm replaces them", () => {
  const { picker, updateState } = renderWith(WorkflowInput, imageInputState([datasetA, datasetB, datasetC]));

  expect(picker.confirmedItems).toEqual([datasetA, datasetB]);
  picker.onChange(["dataset-1", "dataset-3"]);

  expect(lastInputDatasets(updateState)).toEqual([datasetA, datasetC]);
});

test("image input keeps a confirmed dataset that is missing from the tree", () => {
  const { picker, updateState } = renderWith(WorkflowInput, imageInputState([datasetC]));

  picker.onChange(["dataset-1", "dataset-2", "dataset-3"]);

  expect(lastInputDatasets(updateState)).toEqual([datasetA, datasetB, datasetC]);
});

test("plate input offers its confirmed plates and a tree confirm replaces them", async () => {
  const [plate1, plate2, plate3] = [node("plate", 1, "P1"), node("plate", 2, "P2"), node("plate", 3, "P3")];
  const { picker, updateState } = renderWith(PlateWorkflowInput, {
    formData: {}, workflowInputState: { selectedPlates: [plate1, plate2] },
    omeroFileTreeData: { "plate-3": plate3 },
  });

  expect(picker.confirmedItems).toEqual([plate1, plate2]);
  await picker.onChange(["plate-2", "plate-3"]);

  const saved = updateState.mock.calls.map(([change]) => change.workflowInputState).filter(Boolean).pop();
  expect(saved.selectedPlates).toEqual([plate2, plate3]);
});

test("output picker offers the chosen destination dataset", () => {
  const { picker } = renderWith(WorkflowOutput, {
    formData: { selectedDatasets: ["Results"], selectedDatasetId: 12 },
    inputDatasets: [datasetA], omeroFileTreeData: {},
    selectedWorkflow: { name: "cellpose", metadata: { outputs: [] } },
  });

  expect(picker.confirmedItems).toEqual([{ index: "dataset-12", data: "Results" }]);
});

test("single plate input offers the plate it confirmed", () => {
  const plate = node("plate", 4, "P4");
  const { picker } = renderWith(WorkflowInput, {
    ...imageInputState([plate]), formData: { workflowMode: "plates" },
  });
  expect(picker.confirmedItems).toEqual([]);

  act(() => picker.onChange(["plate-4"]));

  expect(DatasetSelectWithPopover.mock.calls.pop()[0].confirmedItems).toEqual([plate]);
});

test("plates listed for a confirmed screen can be expanded", async () => {
  fetchPlatesData.mockResolvedValue({ plates: [{ id: 9, name: "P9", childCount: 0 }] });
  const { picker, updateState } = renderWith(PlateWorkflowInput, {
    formData: {}, workflowInputState: {}, omeroFileTreeData: { "screen-4": { index: "screen-4", children: [] } },
  });

  await picker.onChange(["screen-4"]);

  const tree = updateState.mock.calls.map(([change]) => change.omeroFileTreeData).filter(Boolean).pop();
  expect(tree["plate-9"].isFolder).toBe(true);
});
