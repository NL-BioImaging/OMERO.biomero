// Shared browser children are keys; workflow image lists contain objects.
export function workflowImages(tree, children = []) {
  return children.flatMap((child) => {
    const image = typeof child === 'string' ? tree[child] : child;
    if (!image || typeof image !== 'object' || typeof image.id === 'boolean') return [];
    const id = Number(image.id);
    if (!Number.isSafeInteger(id) || id <= 0) return [];
    return [{ ...image, id, name: image.name ?? image.data ?? `Image ${id}` }];
  });
}

export function reconcileImageSelection(selected, available) {
  const valid = selected.filter(id => available.includes(id));
  return selected.length && !valid.length ? available : valid;
}

// Statuses of an entry in inputContainerImages.
export const CONTAINER_IMAGES_LOADING = 'loading';
export const CONTAINER_IMAGES_COMPLETE = 'complete';
export const CONTAINER_IMAGES_FAILED = 'failed';

// Combined status of the image lists of the selected datasets and plates.
// Anything short of complete means the input list may be a subset.
export function inputImagesStatus(inputDatasets = [], inputContainerImages = {}) {
  const statuses = inputDatasets.map((container) => inputContainerImages[container.index]?.status);
  if (statuses.includes(CONTAINER_IMAGES_FAILED)) return CONTAINER_IMAGES_FAILED;
  if (statuses.some((status) => status !== CONTAINER_IMAGES_COMPLETE)) return CONTAINER_IMAGES_LOADING;
  return CONTAINER_IMAGES_COMPLETE;
}
