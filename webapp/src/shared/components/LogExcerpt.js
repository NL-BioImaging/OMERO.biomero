// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Button, Callout, Collapse, H6, Spinner } from "@blueprintjs/core";

/**
 * A bounded log excerpt for administrators, read when it is opened. The text is shown as plain text.
 *
 * @param {(signal: AbortSignal) => Promise<{available: boolean, files: Array}>} load - reads the excerpt
 * @param {string} title - what the excerpt is, for the heading and the button
 */
export default function LogExcerpt({ load, title }) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState({ status: "idle" });
  const controller = useRef(null);
  useEffect(() => () => controller.current?.abort(), []);
  const toggle = useCallback(async () => {
    setOpen(value => !value);
    if (state.status === "loading" || state.status === "done") return;
    controller.current = new AbortController();
    const { signal } = controller.current;
    setState({ status: "loading" });
    try {
      const data = await load(signal);
      if (!signal.aborted) setState({ status: "done", data });
    } catch (_) {
      if (!signal.aborted) setState({ status: "error" });
    }
  }, [load, state.status]);
  const { status, data } = state;
  return (
    <section aria-label={title}>
      <Button small minimal icon={open ? "chevron-down" : "chevron-right"} aria-expanded={open} onClick={toggle}>{title}</Button>
      <Collapse isOpen={open}>
        {status === "loading" && <Spinner size={20} aria-label={`Loading ${title}`} />}
        {status === "error" && <Callout intent="warning" compact>The log could not be read. Try again later.</Callout>}
        {status === "done" && !data.available && <Callout compact>Logs are not available on this deployment.</Callout>}
        {status === "done" && data.available && data.files.every(file => !file.text) &&
          <p className="text-xs bp5-text-muted">{data.files.some(file => file.limited)
            ? "No lines for this run in the searched part of the log."
            : "Nothing was logged for this item in the available files."}</p>}
        {status === "done" && data.files.filter(file => file.text).map(file => <div key={file.name} className="mt-2">
          <H6 className="m-0 font-mono text-xs">{file.name}</H6>
          {file.searched
            ? <p className="text-xs bp5-text-muted m-0">
              {`Searched ${file.searched}.`}{file.truncated ? " Showing only the last lines found." : ""}
              {file.limited ? " The search could not cover this whole period." : ""}</p>
            : file.truncated && <p className="text-xs bp5-text-muted m-0">Showing the end of the file; earlier lines are left out.</p>}
          <pre className="whitespace-pre-wrap break-words text-xs max-h-96 overflow-auto">{file.text}</pre>
        </div>)}
      </Collapse>
    </section>
  );
}
