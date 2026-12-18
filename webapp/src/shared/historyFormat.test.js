// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { durationLabel, objectUrl, originalFileUrl, workflowSearchUrl } from "./historyFormat";

test("object links are only built for types the web client shows, with numeric IDs", () => {
  expect(objectUrl("Dataset", 7)).toBe("/webclient/?show=dataset-7");
  expect(objectUrl("plate", "12")).toBe("/webclient/?show=plate-12");
  expect(objectUrl("Folder", 1)).toBeNull();
  expect(objectUrl("Image", "7/../x")).toBeNull();
  expect(objectUrl("Image", "")).toBeNull();
});

test("search and file links encode the ID", () => {
  expect(workflowSearchUrl('a"b')).toBe("/webclient/search/?search_query=%22a%22b%22");
  expect(originalFileUrl("9")).toBe("/webclient/get_original_file/9/");
});

test("durations", () => {
  expect(durationLabel("2026-12-01T10:00:00Z", "2026-12-01T10:00:45Z")).toBe("45s");
  expect(durationLabel("2026-12-01T10:00:00Z", "2026-12-01T10:12:00Z")).toBe("12m");
  expect(durationLabel("2026-12-01T10:00:00Z", "2026-12-01T13:05:00Z")).toBe("3h 5m");
  expect(durationLabel("2026-12-01T10:00:00Z", "2026-11-01T10:00:00Z")).toBeNull();
  expect(durationLabel(null, "2026-12-01T10:00:00Z")).toBeNull();
});
