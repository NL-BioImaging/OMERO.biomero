// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

// Plain-language summaries for the failure reasons of BIOMERO.importer's recorded texts, so members need no
// log traces. The server matches the recorded text and sends a reason code (`failure_reason` of the import
// detail). Wording is shared with the workflow failure hints.
const BY_REASON = {
  stopped_after_registration: {
    summary: "The import stopped after some of your data was already registered.",
    next: "Do not import it again. Ask your administrator to check the objects that were created.",
  },
  preprocessing_failed: {
    summary: "The file could not be prepared for import.",
    next: "Check that the file opens in its original software and is complete, then import it again.",
  },
  folder_not_importable: {
    summary: "The files are not in a folder that can be imported.",
    next: "Move the files into your group's import folder and import them again.",
  },
  file_unreadable: {
    summary: "The file could not be read.",
    next: "Check that the file still exists, is fully copied and is not open in another program, then import it again.",
  },
  not_allowed: {
    summary: "You are not allowed to import into this destination, or your account was not recognised.",
    next: "Choose a dataset or screen you can add data to, or ask its owner for access.",
  },
  unsupported_format: {
    summary: "This file format is not supported.",
    next: "Convert the file to a supported format such as OME-TIFF, or ask your administrator whether the format can be added.",
  },
  connection_problem: {
    summary: "OMERO could not be reached for a moment.",
    next: "Wait a few minutes and import again.",
  },
};

export const GENERIC_IMPORT_HINT = {
  summary: "The import did not complete.",
  next: "Try again. If it fails again, send the import ID to your administrator.",
};

/** The hint for a failure reason code; a generic one when no reason is recognised. */
export const importFailureHint = reason => BY_REASON[reason] || GENERIC_IMPORT_HINT;
