// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import DatasetSelectWithPopover from "./DatasetSelectWithPopover";
import { fetchImages, fetchPlateImages, fetchPlatesData, fetchProjectData } from "../../apiService";

let mockContext;
jest.mock("../../AppContext", () => ({ useAppContext: () => mockContext }));
jest.mock("../../apiService", () => ({
  fetchImages: jest.fn(),
  fetchPlateImages: jest.fn(),
  fetchPlatesData: jest.fn(),
  fetchProjectData: jest.fn(),
}));

const node = (index, data, category, isFolder = true) => ({ index, data, category, isFolder, children: [], source: "omero" });
const initialTree = {
  root: { index: "root", data: "root", isFolder: true, children: ["project-1", "screen-2"] },
  "project-1": node("project-1", "Project A", "projects"),
  "screen-2": node("screen-2", "Screen B", "screens"),
};

// Real tree and picker with a small state store, as AppContext provides them.
const Harness = ({ onChange }) => {
  const [state, setState] = useState({
    omeroFileTreeData: initialTree, omeroFileTreeSelection: [], user: { active_group_id: 0 },
  });
  mockContext = {
    state,
    updateState: (change) => setState((current) => ({ ...current, ...(typeof change === "function" ? change(current) : change) })),
    toaster: { show: jest.fn() }, loadOmeroTreeData: jest.fn(), apiLoading: false,
  };
  return (
    <DatasetSelectWithPopover
      buttonText="Pick" onChange={onChange} allowedCategories={["datasets", "plates"]} selectContainerOfImage
    />
  );
};

// Blueprint draws the caret as a plain span inside the node's list item.
const expand = async (name) => {
  /* eslint-disable testing-library/no-node-access */
  const row = (await screen.findByText(name)).closest("li");
  fireEvent.click(row.querySelector(".bp5-tree-node-caret"));
  /* eslint-enable testing-library/no-node-access */
};

const openPicker = () => {
  fetchProjectData.mockResolvedValue({ datasets: [{ id: 5, name: "Dataset C", childCount: 1 }] });
  fetchImages.mockResolvedValue([{ id: 7, name: "cells.tif" }]);
  fetchPlatesData.mockResolvedValue({ plates: [{ id: 9, name: "Plate D", childCount: 0 }] });
  fetchPlateImages.mockResolvedValue([{ id: 8, index: "image-8", name: "well A1.tif" }]);
  render(<Harness onChange={jest.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Pick" }));
};

test("expanding a dataset inside a project lists its images and an image click selects the dataset", async () => {
  openPicker();
  await expand("Project A");
  await expand("Dataset C");
  fireEvent.click(await screen.findByText("cells.tif"));

  expect(screen.getByText("Selected: Dataset C")).toBeInTheDocument();
});

test("expanding a plate inside a screen lists the images of its wells", async () => {
  openPicker();
  await expand("Screen B");
  await expand("Plate D");

  expect(await screen.findByText("well A1.tif")).toBeInTheDocument();
});
