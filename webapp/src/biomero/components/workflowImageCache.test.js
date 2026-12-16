import { workflowImages, reconcileImageSelection, fetchContainerImages } from './workflowImageCache';
import { fetchImages, fetchPlateImages } from '../../apiService';

jest.mock('../../apiService', () => ({ fetchImages: jest.fn(), fetchPlateImages: jest.fn() }));

const imagePage = (firstId, count) =>
  Array.from({ length: count }, (_, offset) => ({ id: firstId + offset, name: `Image ${firstId + offset}` }));

test('resolves image references produced by the shared OMERO browser', () => {
  const tree = { 'image-26': { id: 26, index: 'image-26', data: 'Tilescan.tif' } };
  expect(workflowImages(tree, ['image-26'])).toEqual([
    { id: 26, index: 'image-26', data: 'Tilescan.tif', name: 'Tilescan.tif' },
  ]);
});
test('preserves loaded image objects and excludes unresolved/invalid nodes', () => {
  expect(workflowImages({}, [{ id: 9, name: 'Field' }, 'missing', null, { id: undefined }, { id: true }]))
    .toEqual([{ id: 9, name: 'Field' }]);
});
test('repairs malformed stored selections while preserving valid choices', () => {
  expect(reconcileImageSelection([undefined], [26, 27])).toEqual([26, 27]);
  expect(reconcileImageSelection([27], [26, 27])).toEqual([27]);
  expect(reconcileImageSelection([], [26, 27])).toEqual([]);
});

describe('fetchContainerImages', () => {
  beforeEach(() => jest.resetAllMocks());

  test('fetches every page of a dataset, not only the page the tree shows', () => {
    const pages = [imagePage(1, 200), imagePage(201, 200), imagePage(401, 53)];
    fetchImages.mockImplementation(async (_id, page) => pages[page - 1] || []);
    const onPage = jest.fn();

    // childCount is stale on purpose: the server, not the tree, decides when the list ends.
    return fetchContainerImages({ index: 'dataset-7', childCount: 200 }, { group: 3, onPage })
      .then((images) => {
        expect(images).toHaveLength(453);
        expect(images[452].id).toBe(453);
        expect(fetchImages.mock.calls.map(([id, page, , , group]) => [id, page, group]))
          .toEqual([[7, 1, 3], [7, 2, 3], [7, 3, 3]]);
        expect(onPage.mock.calls.map(([partial]) => partial.length)).toEqual([200, 400, 453]);
      });
  });

  test('asks for the next page after a full one and stops at an empty page', async () => {
    const pages = [imagePage(1, 200), imagePage(201, 200)];
    fetchImages.mockImplementation(async (_id, page) => pages[page - 1] || []);

    await expect(fetchContainerImages({ index: 'dataset-7' })).resolves.toHaveLength(400);
    expect(fetchImages).toHaveBeenCalledTimes(3);
  });

  test('stops when the server repeats a page instead of paging', async () => {
    fetchImages.mockResolvedValue(imagePage(1, 200));

    await expect(fetchContainerImages({ index: 'dataset-7' })).resolves.toHaveLength(200);
    expect(fetchImages).toHaveBeenCalledTimes(2);
  });

  test('loads all images of a plate', async () => {
    fetchPlateImages.mockResolvedValue(imagePage(10, 384));

    await expect(fetchContainerImages({ index: 'plate-12' })).resolves.toHaveLength(384);
    expect(fetchPlateImages).toHaveBeenCalledWith(12);
    expect(fetchImages).not.toHaveBeenCalled();
  });
});
