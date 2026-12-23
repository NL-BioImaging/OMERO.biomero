// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useState } from "react";
import { Button, Callout, Collapse } from "@blueprintjs/core";

/**
 * A failure in plain language for members: what went wrong and what to do next.
 * The raw error text stays folded away under "Details"; the server sends it to administrators only,
 * so members see no Details.
 *
 * @param {{summary: string, next: string}} hint - from the page's failure hint module
 * @param {string} [details] - the recorded error text; only present for administrators
 */
export default function FailureSummary({ hint, details, children }) {
  const [open, setOpen] = useState(false);
  return (
    <Callout intent="danger" icon="error" title={hint.summary} className="my-3">
      <p><strong>What you can do:</strong> {hint.next}</p>
      {children && <div className="mb-2">{children}</div>}
      {details && <div className="mt-1">
        <Button small minimal icon={open ? "chevron-down" : "chevron-right"} aria-expanded={open}
          onClick={() => setOpen(value => !value)}>Details</Button>
        <Collapse isOpen={open}><pre className="whitespace-pre-wrap break-words text-xs max-h-48 overflow-auto">{details}</pre></Collapse>
      </div>}
    </Callout>
  );
}
