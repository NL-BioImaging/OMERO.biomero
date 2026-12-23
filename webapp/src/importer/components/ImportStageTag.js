// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { Tag } from "@blueprintjs/core";

// The stage names BIOMERO.importer records. Status is never shown by colour alone: text, icon and tint.
const STAGE_COMPLETED = "Import Completed";
const STAGE_FAILED = "Import Failed";
const STAGE_STYLES = {
  [STAGE_COMPLETED]: { intent: "success", icon: "tick-circle" },
  [STAGE_FAILED]: { intent: "danger", icon: "error" },
};
const RUNNING_STYLE = { intent: "primary", icon: "refresh" };

export const isFailedStage = stage => stage === STAGE_FAILED;
export const isFinalStage = stage => stage === STAGE_COMPLETED || stage === STAGE_FAILED;

/** The tint of a table row: green when the import completed, red when it failed. */
export const stageRowTint = stage => ({ [STAGE_COMPLETED]: "bg-green-50", [STAGE_FAILED]: "bg-red-50" }[stage] || "");

export function ImportStageTag({ stage, minimal = false }) {
  const { intent, icon } = STAGE_STYLES[stage] || RUNNING_STYLE;
  return <Tag intent={intent} icon={icon} minimal={minimal}>{stage}</Tag>;
}
