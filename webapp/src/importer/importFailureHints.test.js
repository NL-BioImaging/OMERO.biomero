// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { GENERIC_IMPORT_HINT, importFailureHint } from "./importFailureHints";

// The reason codes the server derives from BIOMERO.importer's recorded texts, and the plain-language summary each gets.
const CASES = [
  ["preprocessing_failed", /could not be prepared/],
  ["folder_not_importable", /not in a folder that can be imported/],
  ["file_unreadable", /could not be read/],
  ["not_allowed", /not allowed to import/],
  ["unsupported_format", /format is not supported/],
  ["connection_problem", /could not be reached/],
  ["stopped_after_registration", /already registered/],
];

test.each(CASES)("%s", (reason, summary) => {
  expect(importFailureHint(reason).summary).toMatch(summary);
});

test("anything else gets the generic hint, including a missing reason", () => {
  expect(importFailureHint("something_new")).toBe(GENERIC_IMPORT_HINT);
  expect(importFailureHint(null)).toBe(GENERIC_IMPORT_HINT);
  expect(importFailureHint(undefined)).toBe(GENERIC_IMPORT_HINT);
  expect(GENERIC_IMPORT_HINT.next).toMatch(/send the import ID to your administrator/);
  expect(GENERIC_IMPORT_HINT.next).not.toMatch(/details below/);
});
