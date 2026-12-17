import axios from "axios";
import { fetchAllContainerImages } from "./apiService";

jest.mock("axios", () => {
  const request = jest.fn();
  request.isCancel = () => false;
  return request;
});
jest.mock("./constants", () => ({
  getDjangoConstants: () => ({ urls: { api_images: "/api/images/" } }),
}));

const MAX_REQUESTS = 10;
const imagePage = (firstId, count) =>
  Array.from({ length: count }, (_, offset) => ({ id: firstId + offset, name: `Image ${firstId + offset}` }));

// Serves image pages by their page parameter; fails instead of hanging when
// the code keeps asking for pages.
const serveImagePages = (pageFor) => {
  axios.mockImplementation(async ({ url }) => {
    if (axios.mock.calls.length > MAX_REQUESTS) throw new Error("Too many page requests");
    const page = Number(new URL(url).searchParams.get("page"));
    return { data: { images: pageFor(page) } };
  });
};
const requestedPages = () =>
  axios.mock.calls.map(([{ url }]) => {
    const params = new URL(url).searchParams;
    return [params.get("id"), params.get("page"), params.get("group")];
  });

beforeEach(() => jest.resetAllMocks());

test("fetches every page of a dataset, not only the page the tree shows", async () => {
  const pages = [imagePage(1, 200), imagePage(201, 200), imagePage(401, 53)];
  serveImagePages((page) => pages[page - 1] || []);
  const onPage = jest.fn();

  // childCount is stale on purpose: the server, not the tree, decides when the list ends.
  const images = await fetchAllContainerImages({ index: "dataset-7", childCount: 200 }, { group: 3, onPage });

  expect(images).toHaveLength(453);
  expect(images[452].id).toBe(453);
  expect(requestedPages()).toEqual([["7", "1", "3"], ["7", "2", "3"], ["7", "3", "3"]]);
  expect(onPage.mock.calls.map(([partial]) => partial.length)).toEqual([200, 400, 453]);
});

test("asks for the next page after a full one and stops at an empty page", async () => {
  const pages = [imagePage(1, 200), imagePage(201, 200)];
  serveImagePages((page) => pages[page - 1] || []);

  await expect(fetchAllContainerImages({ index: "dataset-7" })).resolves.toHaveLength(400);
  expect(axios).toHaveBeenCalledTimes(3);
});

test("stops when the server repeats a page instead of paging", async () => {
  serveImagePages(() => imagePage(1, 200));

  await expect(fetchAllContainerImages({ index: "dataset-7" })).resolves.toHaveLength(200);
  expect(axios).toHaveBeenCalledTimes(2);
});

test("loads all images of a plate through its wells", async () => {
  const wells = imagePage(10, 3).map((image) => ({
    WellSamples: [{ Image: { "@id": image.id, Name: image.name } }],
  }));
  axios.mockResolvedValue({ data: { data: wells, meta: { totalCount: 3 } } });

  await expect(fetchAllContainerImages({ index: "plate-12" })).resolves.toHaveLength(3);
  expect(axios.mock.calls[0][0].url).toContain("plate=12");
});
