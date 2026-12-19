// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { GENERIC_IMPORT_HINT, importFailureHint } from "./importFailureHints";

// The failure texts BIOMERO.importer records, and the plain-language summary each gets.
const CASES = [
  ["Preprocessing failed. See container logs for details.", /could not be prepared/],
  ["Order refused: every file must be a local path inside the import folders (base_dir, IMPORT_MOUNT_PATH).", /not in a folder that can be imported/],
  ["Error during import: java.io.IOException: Permission denied: /data/a.tif", /could not be read/],
  ["loci.formats.FormatException: Invalid TIFF file", /could not be read/],
  ["/data/lab/plate 1/img_001.tif is not recognized as file or directory", /could not be read/],
  ["Import failed for /data/a.tif targeting Dataset 7. Reconcile any registered objects before retrying: No such file", /could not be read/],
  ["User 'alice' or group 'lab' not recognized. Contact admin.", /not allowed to import/],
  ["Error: SecurityViolation: cannot link to Dataset 7", /not allowed to import/],
  ["loci.formats.UnknownFormatException: Unknown file format", /format is not supported/],
  ["OMERO connection problem. Retry later; if it repeats, contact admin.", /could not be reached/],
  ["Import interrupted after registration began. Reconcile existing objects; do not reimport.", /already registered/],
];

test.each(CASES)("%s", (description, summary) => {
  expect(importFailureHint(description).summary).toMatch(summary);
});

test("anything else gets the generic hint, including a missing text", () => {
  expect(importFailureHint("Something nobody has seen")).toBe(GENERIC_IMPORT_HINT);
  expect(importFailureHint(null)).toBe(GENERIC_IMPORT_HINT);
  expect(GENERIC_IMPORT_HINT.next).toMatch(/administrator/);
});

test("a broad word does not pick the wrong hint", () => {
  expect(importFailureHint("Reader not found for this file").summary).toMatch(/not supported|did not complete/);
  expect(importFailureHint("Unrecognized format: .xyz").summary).toMatch(/format is not supported/);
});

test("file names and the failed file list never pick a hint", () => {
  const listed = "Import failed for data package 1234. Failed files: ['/data/lab/t128-connect.tif', '/data/lab/unreadable-timeout.tif']";
  expect(importFailureHint(listed)).toBe(GENERIC_IMPORT_HINT);
  expect(importFailureHint("Import failed for /data/x/permission denied corrupt.tif targeting Dataset 7")).toBe(GENERIC_IMPORT_HINT);
  // The reason still counts when a file is named next to it.
  expect(importFailureHint("Failed to read /data/a.tif: Permission denied").summary).toMatch(/could not be read/);
});
