// The BIOMERO apps in navbar order. Each entry names the WEBCLIENT.UI flag that
// enables it and the label, icon and description shown in the navbar and on the
// task choice cards, so adding an app is one entry here.
export const APPS = [
  {
    name: "import",
    enabledFlag: "IMPORTER_ENABLED",
    label: "Import",
    icon: "cloud-upload",
    description: "Bring new images from your group's data folders into OMERO.",
    // Shown instead of description when the web uploader is enabled.
    uploadDescription:
      "Bring new images into OMERO from your group's data folders, or " +
      "upload them from your computer.",
  },
  {
    name: "biomero",
    enabledFlag: "ANALYZER_ENABLED",
    label: "Analyze",
    icon: "data-sync",
    description:
      "Run workflows on images that are already in OMERO. You choose " +
      "them from OMERO, not from the data folders.",
  },
  {
    name: "data-analysis",
    enabledFlag: "DATA_ANALYSIS_ENABLED",
    label: "Data Analysis",
    icon: "applications",
    description: "Explore OMERO data and results in an analysis workspace.",
  },
];

export const enabledApps = (ui) => APPS.filter((app) => Boolean(ui[app.enabledFlag]));

// Returns "" when the user still has to choose between several enabled apps,
// so BIOMERO opens on the task choice instead of silently picking the Importer.
export const resolveAppName = (requested, apps) => {
  if (apps.some((app) => app.name === requested)) return requested;
  return apps.length === 1 ? apps[0].name : "";
};
