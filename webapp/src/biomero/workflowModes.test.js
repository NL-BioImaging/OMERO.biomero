import {
  getWorkflowModes,
  isWorkflowAvailableInTab,
  versionRepoUrl,
  compareDescriptorInputs,
} from "./workflowModes";

describe("workflow modes", () => {
  test("keeps descriptor plate workflows plate-only by default", () => {
    const modes = getWorkflowModes(
      "plate_tool",
      {},
      { "requires-plate": true }
    );

    expect(modes).toEqual({
      supportsImages: false,
      supportsPlates: true,
      requiresZarr: true,
      isDualMode: false,
    });
  });

  test("allows one configured workflow in both tabs without duplicating it", () => {
    const modes = getWorkflowModes(
      "shared_tool",
      { dual_mode_workflows: '["shared_tool"]' },
      { "requires-plate": true }
    );

    expect(isWorkflowAvailableInTab(modes, "images", true)).toBe(true);
    expect(isWorkflowAvailableInTab(modes, "plates", true)).toBe(true);
    expect(modes.isDualMode).toBe(true);
  });

  test("does not expose plate or ZARR modes when importer integration is off", () => {
    const modes = getWorkflowModes(
      "shared_tool",
      {
        plate_workflows: '["shared_tool"]',
        dual_mode_workflows: '["shared_tool"]',
      }
    );

    expect(isWorkflowAvailableInTab(modes, "images", false)).toBe(false);
    expect(isWorkflowAvailableInTab(modes, "plates", false)).toBe(false);
  });

  test("ignores malformed workflow lists instead of breaking the run panel", () => {
    const modes = getWorkflowModes("image_tool", {
      plate_workflows: "not-json",
      dual_mode_workflows: "{}",
    });

    expect(modes.supportsImages).toBe(true);
    expect(modes.supportsPlates).toBe(false);
  });
});

describe("descriptor versions", () => {
  test.each([
    ["https://github.com/o/r/tree/v0.5.0", "https://github.com/o/r/tree/v0.6.2"],
    ["https://github.com/o/r/tree/v0.5.0/config.yaml", "https://github.com/o/r/tree/v0.6.2/config.yaml"],
    ["https://github.com/o/r", null],
    [undefined, null],
  ])("derives the URL of another version from %s", (configured, expected) => {
    expect(versionRepoUrl(configured, "v0.6.2")).toBe(expected);
  });

  test("lists removed, new and changed parameters by name, ignoring server inputs", () => {
    const configured = [
      { id: "keep", type: "integer" }, { id: "gone", name: "Gone one" },
      { id: "kind", type: "string", "value-choices": ["a", "b"] },
      { id: "flag", "command-line-flag": "--x" }, { id: "cytomine_host" },
    ];
    const selected = [
      { id: "keep", type: "float" }, { id: "fresh", name: "Fresh" },
      { id: "kind", type: "string", "value-choices": ["a"] },
      { id: "flag", "command-line-flag": "--y" }, { id: "output", "set-by-server": true },
    ];
    expect(compareDescriptorInputs(configured, selected)).toEqual({
      removed: ["Gone one"], added: ["Fresh"], changed: ["keep", "kind", "flag"],
    });
  });

  test("reports nothing for identical inputs", () => {
    const inputs = [{ id: "a", type: "string", "value-choices": ["x"] }];
    expect(compareDescriptorInputs(inputs, [...inputs])).toEqual({ removed: [], added: [], changed: [] });
  });
});
