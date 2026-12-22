// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useState } from "react";
import { Button, Callout, Dialog, DialogBody, DialogFooter, FormGroup, InputGroup } from "@blueprintjs/core";
import { cancelWorkflowRun } from "../../apiService";

// The longest reason the server accepts (biomero's CANCEL_REASON_MAX_LENGTH).
export const REASON_MAX_LENGTH = 200;

const errorText = error => error?.response?.data?.error
  || "Could not abort this run. Check your connection and OMERO login.";

/**
 * Abort button of a run with a confirmation dialog. Render it only when the server says the run can be
 * cancelled (`can_cancel`); the server decides again when the request arrives.
 *
 * @param {string} id - the run's workflow ID
 * @param {boolean} offered - whether the button shows; keep the component mounted either way, so an open dialog
 *   and its answer survive a refresh that makes the run no longer cancellable
 * @param {string} label - what to call the run in the button's accessible name
 * @param {Function} onAnswered - called with the outcome as soon as the server answered, so the page refreshes
 */
export default function AbortRunButton({ id, label, offered = true, onAnswered, ...buttonProps }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [answer, setAnswer] = useState(null);
  const close = () => { setOpen(false); setAnswer(null); setError(""); setReason(""); };
  const abort = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await cancelWorkflowRun(id, reason.trim());
      setAnswer(result);
      onAnswered?.(result.outcome);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return <>
    {offered && <Button {...buttonProps} intent="danger" icon="stop" aria-label={`Abort run ${label}`} onClick={() => setOpen(true)}>Abort</Button>}
    <Dialog isOpen={open} onClose={busy ? undefined : close} title="Abort this run?">
      <DialogBody>
        {answer ? <Callout intent={answer.outcome === "finished" ? "warning" : "success"} role="status">{answer.message}</Callout> : <>
          <p>
            The run stops at its next step and its Slurm jobs are cancelled. Results that are already stored stay.
            This cannot be undone.
          </p>
          <FormGroup label="Reason (optional)" labelFor={`abort-reason-${id}`}
            helperText={`Kept with the run, so its owner can see why it was stopped. At most ${REASON_MAX_LENGTH} characters.`}>
            <InputGroup id={`abort-reason-${id}`} value={reason} maxLength={REASON_MAX_LENGTH} disabled={busy}
              onChange={event => setReason(event.target.value)} />
          </FormGroup>
          {error && <Callout intent="danger" icon="error" role="alert">{error}</Callout>}
        </>}
      </DialogBody>
      <DialogFooter actions={answer
        ? <Button onClick={close}>Done</Button>
        : <>
          <Button onClick={close} disabled={busy}>Keep running</Button>
          <Button intent="danger" icon="stop" loading={busy} onClick={abort}>Abort run</Button>
        </>} />
    </Dialog>
  </>;
}
