import { fetchImages, fetchPlateImages } from '../../apiService';

// Shared browser children are keys; older workflow caches contain objects.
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

// The OMERO tree shows only the first page of a dataset's images. A workflow
// must run on every image of a selected dataset or plate, so fetch the whole
// list from the server. A short or empty page ends a dataset; a page with no
// new images means the server ignores paging. onPage receives the list so far.
export async function fetchContainerImages(container, { group = -1, onPage } = {}) {
  const [type, rawId] = container.index.split('-');
  const id = parseInt(rawId, 10);
  if (type === 'plate') {
    const images = await fetchPlateImages(id);
    onPage?.(images);
    return images;
  }
  if (type !== 'dataset') return [];

  const imagesById = new Map();
  let firstPageSize = 0;
  for (let page = 1; ; page += 1) {
    const pageImages = await fetchImages(id, page, false, false, group);
    const knownCount = imagesById.size;
    pageImages.forEach((image) => imagesById.set(image.id, image));
    if (page === 1) firstPageSize = pageImages.length;
    if (imagesById.size > knownCount) onPage?.([...imagesById.values()]);
    const isLastPage = pageImages.length === 0 || pageImages.length < firstPageSize;
    if (isLastPage || imagesById.size === knownCount) break;
  }
  return [...imagesById.values()];
}
