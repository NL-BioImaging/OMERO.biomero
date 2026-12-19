// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

// Links and labels shared by Previous runs, Analyze > Status and Import > Monitor.

// Types the OMERO web client can show; links for other types are never built.
const LINKABLE_TYPES = ["project", "dataset", "screen", "plate", "image"];

/** Link to an OMERO object, or null when the type is not one the web client shows. */
export const objectUrl = (type, id) => {
  const kind = String(type).toLowerCase();
  return LINKABLE_TYPES.includes(kind) && /^\d+$/.test(String(id)) ? `/webclient/?show=${kind}-${id}` : null;
};

/** Link to the OMERO search for a workflow or import ID. */
export const workflowSearchUrl = id => `/webclient/search/?search_query=${encodeURIComponent(`"${id}"`)}`;

/** Link to download an OMERO file, such as an attached Slurm job log. */
export const originalFileUrl = fileId => `/webclient/get_original_file/${Number(fileId)}/`;

export const startedLabel = value => {
  const date = new Date(value);
  return value && !Number.isNaN(date.getTime()) ? date.toLocaleString() : "Start time unavailable";
};

/** "45s", "12m" or "3h 5m" between two times, or null when either is missing or they are out of order. */
export const durationLabel = (started, ended) => {
  if (!started || !ended) return null;
  const seconds = Math.floor((new Date(ended) - new Date(started)) / 1000);
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
};
