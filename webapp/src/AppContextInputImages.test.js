import React from "react";
import { act, render } from "@testing-library/react";
import { AppProvider, useAppContext } from "./AppContext";
import { fetchImages } from "./apiService";

jest.mock("./apiService", () => ({ fetchImages: jest.fn(), fetchPlateImages: jest.fn() }));
jest.mock("./constants", () => ({
  getDjangoConstants: () => ({ user: { active_group_id: 3 }, urls: {}, ui: {} }),
}));

const imagePage = (firstId, count) =>
  Array.from({ length: count }, (_, offset) => ({ id: firstId + offset, name: `Image ${firstId + offset}` }));
const dataset = { index: "dataset-7", id: 7, data: "Large dataset", childCount: 450 };
const treeNode = { ...dataset, children: imagePage(1, 200).map((image) => `image-${image.id}`) };

const mountProvider = () => {
  const context = {};
  const Probe = () => {
    Object.assign(context, useAppContext());
    return null;
  };
  render(<AppProvider><Probe /></AppProvider>);
  act(() => context.updateState({ omeroFileTreeData: { [dataset.index]: treeNode } }));
  return context;
};

beforeEach(() => jest.resetAllMocks());

test("keeps the full image list of a dataset apart from the tree's first page", async () => {
  const pages = [imagePage(1, 200), imagePage(201, 200), imagePage(401, 50)];
  fetchImages.mockImplementation(async (_id, page) => pages[page - 1] || []);
  const context = mountProvider();

  await act(() => context.loadImagesForDataset({ dataset, group: 3 }));

  expect(context.state.inputContainerImages[dataset.index]).toHaveLength(450);
  expect(context.state.omeroFileTreeData[dataset.index]).toEqual(treeNode);
});

test("drops a partly loaded image list when a page fails", async () => {
  fetchImages
    .mockResolvedValueOnce(imagePage(1, 200))
    .mockRejectedValueOnce(new Error("Request failed"));
  const context = mountProvider();

  await act(() => context.loadImagesForDataset({ dataset, group: 3 }));

  expect(context.state.inputContainerImages).not.toHaveProperty(dataset.index);
  expect(context.apiError).toBe("Request failed");
});
