import React from "react";
import { FormGroup, Radio, RadioGroup } from "@blueprintjs/core";
import { HistoryFieldCue } from "./HistoryFeedback";

// BIOMERO core reads a run's CPU/GPU choice from the workflow input with this id.
export const GPU_INPUT_ID = "use_gpu";

const BOOLEAN_TYPES = ["boolean", "Boolean"];
const GPU = "gpu";
const CPU = "cpu";

export const CONSEQUENCE_NOTE =
  "GPU is usually faster per image, but the run waits for a free GPU, so it can stay " +
  "pending longer when the GPU queue is busy, and GPU time may cost more of your compute " +
  "budget. CPU often starts sooner on a busy cluster but is slower per image.";

export const ADMIN_SCHEDULED_NOTE =
  "Your administrator decides whether this workflow is queued for a GPU; this choice " +
  "only tells the workflow whether to use one.";

// Workflows that run on both offer the choice as a Boolean use_gpu input.
export const findGpuInput = (inputs = []) =>
  inputs.find((input) => input.id === GPU_INPUT_ID && BOOLEAN_TYPES.includes(input.type));

// The administrator's per-workflow default applies when runs can switch the
// Slurm resources, as core uses it for a run that does not choose. Otherwise
// keep the descriptor's default, which only steers the workflow itself.
export const gpuChoiceDefault = (input, computeOptions) =>
  computeOptions?.gpuPerRun
    ? Boolean(computeOptions.gpuDefault)
    : Boolean(input["default-value"]);

const ComputeResourceChoice = ({ input, value, defaultValue, perRun, onChange }) => {
  const label = (text, isGpu) => (isGpu === defaultValue ? `${text} (default)` : text);
  return (
    <FormGroup
      label={<span>Compute resource <HistoryFieldCue field={input.id} /></span>}
      helperText={perRun === false ? `${CONSEQUENCE_NOTE} ${ADMIN_SCHEDULED_NOTE}` : CONSEQUENCE_NOTE}
    >
      <RadioGroup
        inline
        name={input.id}
        selectedValue={value === true || value === "true" ? GPU : CPU}
        onChange={(e) => onChange(e.currentTarget.value === GPU)}
      >
        <Radio value={CPU} label={label("CPU", false)} />
        <Radio value={GPU} label={label("GPU", true)} />
      </RadioGroup>
    </FormGroup>
  );
};

export default ComputeResourceChoice;
