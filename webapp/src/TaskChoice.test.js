// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AppRouter } from "./index";

let mockConfig = {};
const mockLoadBiomeroConfig = jest.fn();
jest.mock("./AppContext", () => ({
  AppProvider: ({ children }) => <>{children}</>,
  useAppContext: () => ({ state: { config: mockConfig }, loadBiomeroConfig: mockLoadBiomeroConfig }),
}));
jest.mock("./importer/ImporterApp", () => () => <div>Importer test screen</div>);
jest.mock("./biomero/BiomeroApp", () => () => <div>Analyzer test screen</div>);
jest.mock("./data-analysis/DataAnalysisApp", () => () => <div>Data Analysis test screen</div>);

const renderAt = (entry) =>
  render(<MemoryRouter initialEntries={[entry]}><AppRouter /></MemoryRouter>);

const enableApps = (ui) => {
  window.WEBCLIENT = {
    UI: { IMPORTER_ENABLED: false, ANALYZER_ENABLED: false, DATA_ANALYSIS_ENABLED: false, ...ui },
  };
};

beforeEach(() => {
  mockConfig = {};
  enableApps({ IMPORTER_ENABLED: true, ANALYZER_ENABLED: true });
});

const IMPORT_ONLY = "Bring new images from your group's data folders into OMERO.";
const IMPORT_OR_UPLOAD =
  "Bring new images into OMERO from your group's data folders, or upload them from your computer.";

test.each([
  ["enabled", { UPLOADER: { enabled: true } }, IMPORT_OR_UPLOAD],
  ["enabled as the string True", { UPLOADER: { enabled: "True" } }, IMPORT_OR_UPLOAD],
  ["disabled", { UPLOADER: { enabled: false } }, IMPORT_ONLY],
  ["missing", {}, IMPORT_ONLY],
])("the Import card mentions upload only when the uploader is %s", (_state, config, text) => {
  mockConfig = config;
  renderAt("/");
  expect(mockLoadBiomeroConfig).toHaveBeenCalled();
  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.queryByText(text === IMPORT_ONLY ? IMPORT_OR_UPLOAD : IMPORT_ONLY)).not.toBeInTheDocument();
});

test("opens on a task choice instead of the Importer", () => {
  renderAt("/");
  expect(screen.getByText("What would you like to do?")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open Import" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open Analyze" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Open Data Analysis" })).not.toBeInTheDocument();
  expect(screen.queryByText("Importer test screen")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { current: "page" })).not.toBeInTheDocument();
});

test.each([
  ["Open Analyze", "Analyze", "Analyzer test screen"],
  ["Open Import", "Import", "Importer test screen"],
])("the %s card opens that app and marks it active", (card, navButton, screenText) => {
  renderAt("/");
  fireEvent.click(screen.getByRole("button", { name: card }));
  expect(screen.getByText(screenText)).toBeInTheDocument();
  expect(screen.queryByText("What would you like to do?")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { current: "page" })).toHaveAccessibleName(navButton);
});

test("the choice skips loading the config when no card depends on the uploader", () => {
  enableApps({ ANALYZER_ENABLED: true, DATA_ANALYSIS_ENABLED: true });
  renderAt("/");
  expect(screen.getByText("What would you like to do?")).toBeInTheDocument();
  expect(mockLoadBiomeroConfig).not.toHaveBeenCalled();
});

test("only the active app gets a filled primary navbar button", () => {
  renderAt("/?tab=biomero");
  const active = screen.getByRole("button", { name: "Analyze", exact: true });
  const inactive = screen.getByRole("button", { name: "Import", exact: true });
  expect(active).toHaveClass("bp5-intent-primary");
  expect(active).not.toHaveClass("bp5-minimal");
  expect(inactive).toHaveClass("bp5-minimal");
  expect(inactive).not.toHaveClass("bp5-intent-primary");
});

test("an explicit tab skips the choice", () => {
  renderAt("/?tab=biomero");
  expect(screen.getByText("Analyzer test screen")).toBeInTheDocument();
  expect(screen.queryByText("What would you like to do?")).not.toBeInTheDocument();
});

test("a single enabled app opens directly", () => {
  enableApps({ ANALYZER_ENABLED: true });
  renderAt("/");
  expect(screen.getByText("Analyzer test screen")).toBeInTheDocument();
  expect(screen.queryByText("What would you like to do?")).not.toBeInTheDocument();
});

test("no enabled app says so instead of showing an empty choice", () => {
  enableApps({});
  renderAt("/");
  expect(screen.getByText("No BIOMERO applications are enabled.")).toBeInTheDocument();
  expect(screen.queryByText("What would you like to do?")).not.toBeInTheDocument();
});
