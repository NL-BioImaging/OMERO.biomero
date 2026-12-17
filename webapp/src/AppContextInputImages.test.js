import React from "react";
import { act, render } from "@testing-library/react";
import { AppProvider, useAppContext } from "./AppContext";
import { fetchAllContainerImages } from "./apiService";
import { inputImagesStatus } from "./biomero/components/workflowImageCache";

jest.mock("./apiService", () => ({ fetchAllContainerImages: jest.fn() }));
jest.mock("./constants", () => ({
  getDjangoConstants: () => ({ user: { active_group_id: 3 }, urls: {}, ui: {} }),
}));

const imagePage = (firstId, count) =>
  Array.from({ length: count }, (_, offset) => ({ id: firstId + offset, name: `Image ${firstId + offset}` }));
const dataset = { index: "dataset-7", id: 7, data: "Large dataset", childCount: 450 };
const smallDataset = { index: "dataset-8", id: 8, data: "Small dataset", childCount: 10 };
const treeNode = { ...dataset, children: imagePage(1, 200).map((image) => `image-${image.id}`) };

const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};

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
  fetchAllContainerImages.mockImplementation(async (_container, { onPage }) => {
    onPage(imagePage(1, 200));
    return imagePage(1, 450);
  });
  const context = mountProvider();

  await act(() => context.loadImagesForDataset({ dataset, group: 3 }));

  expect(fetchAllContainerImages).toHaveBeenCalledWith(dataset, expect.objectContaining({ group: 3 }));
  expect(context.state.inputContainerImages[dataset.index].images).toHaveLength(450);
  expect(context.state.inputContainerImages[dataset.index].status).toBe("complete");
  expect(context.state.omeroFileTreeData[dataset.index]).toEqual(treeNode);
});

test("keeps the input incomplete while one of two datasets is still loading", async () => {
  const largeLoad = deferred();
  fetchAllContainerImages.mockImplementation(async (container, { onPage }) => {
    if (container.index === smallDataset.index) return imagePage(1001, 10);
    onPage(imagePage(1, 200));
    return largeLoad.promise;
  });
  const context = mountProvider();
  const selected = [dataset, smallDataset];

  let largeDone;
  await act(async () => {
    largeDone = context.loadImagesForDataset({ dataset, group: 3 });
    await context.loadImagesForDataset({ dataset: smallDataset, group: 3 });
  });

  expect(context.state.inputContainerImages[dataset.index].images).toHaveLength(200);
  expect(inputImagesStatus(selected, context.state.inputContainerImages)).toBe("loading");

  await act(async () => {
    largeLoad.resolve(imagePage(1, 450));
    await largeDone;
  });
  expect(inputImagesStatus(selected, context.state.inputContainerImages)).toBe("complete");
});

test("marks a dataset as failed and drops its partial list when a page fails", async () => {
  fetchAllContainerImages.mockImplementation(async (_container, { onPage }) => {
    onPage(imagePage(1, 200));
    throw new Error("Request failed");
  });
  const context = mountProvider();

  await act(() => context.loadImagesForDataset({ dataset, group: 3 }));

  expect(context.state.inputContainerImages[dataset.index]).toEqual({ images: [], status: "failed" });
  expect(context.apiError).toBe("Request failed");
});

test("a late page does not restore the list of a deselected dataset", async () => {
  const load = deferred();
  fetchAllContainerImages.mockReturnValue(load.promise);
  const context = mountProvider();

  let done;
  act(() => { done = context.loadImagesForDataset({ dataset, group: 3 }); });
  act(() => context.updateState({ inputContainerImages: {} }));
  await act(async () => {
    load.resolve(imagePage(1, 450));
    await done;
  });

  expect(context.state.inputContainerImages).not.toHaveProperty(dataset.index);
});
