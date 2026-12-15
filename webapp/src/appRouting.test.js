import { enabledAppNames, resolveAppName } from "./appRouting";

const all = {
  importer_enabled: true,
  analyzer_enabled: true,
  data_analysis_enabled: true,
};

test("routes explicitly between Import, Analyze, and Data Analysis", () => {
  expect(resolveAppName("import", all)).toBe("import");
  expect(resolveAppName("data-analysis", all)).toBe("data-analysis");
  expect(resolveAppName("biomero", all)).toBe("biomero");
});

test.each([[null], [""], ["unknown"]])(
  "leaves the choice to the user when tab is %p and several apps are enabled",
  (requested) => {
    expect(resolveAppName(requested, all)).toBe("");
  }
);

test("opens the only enabled application without asking", () => {
  expect(
    resolveAppName(null, {
      importer_enabled: false,
      analyzer_enabled: true,
      data_analysis_enabled: false,
    })
  ).toBe("biomero");
});

test("disabled applications cannot be selected by query parameter", () => {
  const importAndAnalyze = {
    importer_enabled: true,
    analyzer_enabled: true,
    data_analysis_enabled: false,
  };
  expect(resolveAppName("data-analysis", importAndAnalyze)).toBe("");
  expect(
    resolveAppName("data-analysis", { ...importAndAnalyze, importer_enabled: false })
  ).toBe("biomero");
});

test("lists enabled applications in navbar order", () => {
  expect(enabledAppNames(all)).toEqual(["import", "biomero", "data-analysis"]);
  expect(enabledAppNames({ analyzer_enabled: true })).toEqual(["biomero"]);
  expect(enabledAppNames({})).toEqual([]);
});
