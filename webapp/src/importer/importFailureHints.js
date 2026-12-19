// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

// Plain-language summaries for the failure texts BIOMERO.importer records, so
// members need no log traces. The first matching rule wins, so the most specific
// texts come first. Wording is shared with the workflow failure hints.
const RULES = [
  {
    pattern: /interrupted after registration|do not reimport|post-registration/i,
    summary: "The import stopped after some of your data was already registered.",
    next: "Do not import it again. Ask your administrator to check the objects that were created.",
  },
  {
    pattern: /preprocessing failed/i,
    summary: "The file could not be prepared for import.",
    next: "Check that the file opens in its original software and is complete, then import it again.",
  },
  {
    pattern: /order refused|allowed_import_roots|inside the import folders/i,
    summary: "The files are not in a folder that can be imported.",
    next: "Move the files into your group's import folder and import them again.",
  },
  {
    pattern: /permission denied|no such file|file not found|cannot read|unreadable|corrupt|truncated|end of file|ioexception|invalid tiff file|not recognized as (a )?file or directory/i,
    summary: "The file could not be read.",
    next: "Check that the file still exists, is fully copied and is not open in another program, then import it again.",
  },
  {
    pattern: /(user|group|account)\b[^.]*not recognized|not a member|not allowed|security ?violation|cannot link|insufficient|may not/i,
    summary: "You are not allowed to import into this destination, or your account was not recognised.",
    next: "Choose a dataset or screen you can add data to, or ask its owner for access.",
  },
  {
    pattern: /unknown (file )?format|unsupported|not supported|no reader|unrecognized format/i,
    summary: "This file format is not supported.",
    next: "Convert the file to a supported format such as OME-TIFF, or ask your administrator whether the format can be added.",
  },
  {
    pattern: /connection problem|connect|timed out|timeout|unavailable/i,
    summary: "OMERO could not be reached for a moment.",
    next: "Wait a few minutes and import again.",
  },
];

export const GENERIC_IMPORT_HINT = {
  summary: "The import did not complete.",
  next: "Try again. If it fails again, send the import ID and the details below to your administrator.",
};

// The importer records "Failed files: [...]" and paths with its message. File names say nothing
// about why an import failed ("my-connect.tif"), so only the reason text is matched.
const failureReason = description => String(description || "")
  .replace(/Failed files:.*$/is, " ")
  .replace(/\[[^\]]*\]/g, " ")
  .replace(/(["'])[^"']*\1/g, " ")
  .replace(/\S*[\\/]\S*|\S+\.\w{1,6}\b/g, " ");

/** The hint for a recorded failure text; a generic one when no reason is recorded or none matches. */
export const importFailureHint = description => {
  const reason = failureReason(description);
  return RULES.find(({ pattern }) => pattern.test(reason)) || GENERIC_IMPORT_HINT;
};
