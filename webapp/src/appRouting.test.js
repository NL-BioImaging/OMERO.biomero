import { enabledApps, resolveAppName } from "./appRouting";

const allUi = {
  IMPORTER_ENABLED: true,
  ANALYZER_ENABLED: true,
  DATA_ANALYSIS_ENABLED: true,
};
const resolve = (requested, ui) => resolveAppName(requested, enabledApps(ui));

test("routes explicitly between Import, Analyze, and Data Analysis", () => {
  expect(resolve("import", allUi)).toBe("import");
  expect(resolve("data-analysis", allUi)).toBe("data-analysis");
  expect(resolve("biomero", allUi)).toBe("biomero");
});

test.each([[null], [""], ["unknown"]])(
  "leaves the choice to the user when tab is %p and several apps are enabled",
  (requested) => {
    expect(resolve(requested, allUi)).toBe("");
  }
);

test("opens the only enabled application without asking", () => {
  expect(resolve(null, { ANALYZER_ENABLED: true })).toBe("biomero");
});

test("disabled applications cannot be selected by query parameter", () => {
  const importAndAnalyze = { IMPORTER_ENABLED: true, ANALYZER_ENABLED: true, DATA_ANALYSIS_ENABLED: false };
  expect(resolve("data-analysis", importAndAnalyze)).toBe("");
  expect(resolve("data-analysis", { ...importAndAnalyze, IMPORTER_ENABLED: false })).toBe("biomero");
});

test("lists enabled applications in navbar order", () => {
  const names = (ui) => enabledApps(ui).map((app) => app.name);
  expect(names(allUi)).toEqual(["import", "biomero", "data-analysis"]);
  expect(names({ ANALYZER_ENABLED: true, IMPORTER_ENABLED: false })).toEqual(["biomero"]);
  expect(names({})).toEqual([]);
});
