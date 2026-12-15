const APP_ORDER = ["import", "biomero", "data-analysis"];

export const enabledAppNames = (ui) => {
  const enabled = {
    import: Boolean(ui.importer_enabled),
    biomero: Boolean(ui.analyzer_enabled),
    "data-analysis": Boolean(ui.data_analysis_enabled),
  };
  return APP_ORDER.filter((name) => enabled[name]);
};

// Returns "" when the user still has to choose between several enabled apps,
// so BIOMERO opens on the task choice instead of silently picking the Importer.
export const resolveAppName = (requested, ui) => {
  const enabledApps = enabledAppNames(ui);
  if (enabledApps.includes(requested)) return requested;
  return enabledApps.length === 1 ? enabledApps[0] : "";
};
