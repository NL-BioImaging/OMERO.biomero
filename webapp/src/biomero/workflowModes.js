export const parseWorkflowList = (value) => {
  if (Array.isArray(value)) return value;
  if (!value) return [];

  try {
    const parsed = JSON.parse(value);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
};

// Keep descriptor interpretation in one place. Zarr version is an explicit
// admin choice until Bilayers defines a version capability field.
export const getDescriptorInputRequirements = (metadata = {}) => ({
  requiresPlate: metadata?.['requires-plate'] ?? null,
  requiresZarr: metadata?.['requires-zarr'] ?? null,
  isBilayers: metadata?.['schema-version']
    ? String(metadata['schema-version']).startsWith('bilayers') : null,
});

export const getWorkflowInputRequirements = (item = {}, descriptor = {}) => {
  const supportsPlates = !!item.isPlateWorkflow || descriptor?.requiresPlate === true;
  const requiresZarr = !!item.isZarrWorkflow || descriptor?.requiresZarr === true || supportsPlates;
  return {
    supportsPlates,
    requiresZarr,
    useZarrV3: requiresZarr && !!item.useZarrV3,
  };
};

export const getZarrVersionLabel = (useZarrV3) => useZarrV3
  ? 'Zarr v3 / OME-Zarr 0.5' : 'Zarr v2 / OME-Zarr 0.4';

export const getWorkflowModes = (workflowName, uiConfig = {}, metadata = {}) => {
  const plateWorkflows = parseWorkflowList(uiConfig.plate_workflows);
  const zarrWorkflows = parseWorkflowList(uiConfig.zarr_workflows);
  const dualModeWorkflows = parseWorkflowList(uiConfig.dual_mode_workflows);

  const { supportsPlates, requiresZarr } = getWorkflowInputRequirements({
    isPlateWorkflow: plateWorkflows.includes(workflowName),
    isZarrWorkflow: zarrWorkflows.includes(workflowName),
  }, getDescriptorInputRequirements(metadata));
  const supportsImages =
    !supportsPlates || dualModeWorkflows.includes(workflowName);

  return {
    supportsImages,
    supportsPlates,
    requiresZarr,
    isDualMode: supportsImages && supportsPlates,
  };
};

export const isWorkflowAvailableInTab = (
  modes,
  tab,
  isImporterEnabled
) => {
  if (tab === "plates") {
    return isImporterEnabled && modes.supportsPlates;
  }

  return modes.supportsImages && (!modes.requiresZarr || isImporterEnabled);
};

// Inputs the form never shows, filled in by the server instead of the user.
export const isServerManagedInput = (input) =>
  input.id.startsWith('cytomine') || !!input['set-by-server'] || !!input['output-dir-set'];

// The configured descriptor URL points at one version (.../tree/v0.5.0[/file]);
// give the same URL for another version, or null when it names no version.
export const versionRepoUrl = (configuredUrl, version) =>
  /\/tree\/v[\d.]+/.test(configuredUrl || '')
    ? configuredUrl.replace(/(\/tree\/)v[\d.]+/, `$1${version}`)
    : null;

const comparedInputFields = ['type', 'value-choices', 'command-line-flag'];

// Which parameters a user would miss or meet when the run uses another
// descriptor version than the form shows. Names are the labels users see.
export const compareDescriptorInputs = (configuredInputs = [], selectedInputs = []) => {
  const userInputs = (inputs) => new Map(
    inputs.filter((input) => !isServerManagedInput(input)).map((input) => [input.id, input]));
  const configured = userInputs(configuredInputs);
  const selected = userInputs(selectedInputs);
  const label = (input) => input.name || input.id;
  const differs = (id) => comparedInputFields.some(
    (field) => JSON.stringify(configured.get(id)[field]) !== JSON.stringify(selected.get(id)[field]));
  return {
    removed: [...configured.keys()].filter((id) => !selected.has(id)).map((id) => label(configured.get(id))),
    added: [...selected.keys()].filter((id) => !configured.has(id)).map((id) => label(selected.get(id))),
    changed: [...configured.keys()].filter((id) => selected.has(id) && differs(id)).map((id) => label(configured.get(id))),
  };
};
