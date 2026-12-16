import {
  workflowImages, reconcileImageSelection, inputImagesStatus,
  CONTAINER_IMAGES_COMPLETE, CONTAINER_IMAGES_FAILED, CONTAINER_IMAGES_LOADING,
} from './workflowImageCache';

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


describe('inputImagesStatus', () => {
  const datasets = [{ index: 'dataset-1' }, { index: 'dataset-2' }];
  const entry = (status) => ({ images: [], status });

  test('is complete only when every selected container has its full list', () => {
    expect(inputImagesStatus(datasets, {
      'dataset-1': entry(CONTAINER_IMAGES_COMPLETE), 'dataset-2': entry(CONTAINER_IMAGES_COMPLETE),
    })).toBe(CONTAINER_IMAGES_COMPLETE);
    expect(inputImagesStatus([], {})).toBe(CONTAINER_IMAGES_COMPLETE);
  });

  test('is loading while one container is still loading or not requested yet', () => {
    expect(inputImagesStatus(datasets, {
      'dataset-1': entry(CONTAINER_IMAGES_COMPLETE), 'dataset-2': entry(CONTAINER_IMAGES_LOADING),
    })).toBe(CONTAINER_IMAGES_LOADING);
    expect(inputImagesStatus(datasets, { 'dataset-1': entry(CONTAINER_IMAGES_COMPLETE) }))
      .toBe(CONTAINER_IMAGES_LOADING);
  });

  test('reports a failed container even while another one loads', () => {
    expect(inputImagesStatus(datasets, {
      'dataset-1': entry(CONTAINER_IMAGES_FAILED), 'dataset-2': entry(CONTAINER_IMAGES_LOADING),
    })).toBe(CONTAINER_IMAGES_FAILED);
  });
});
