// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import BiomeroApp from "./BiomeroApp";

const mockUpdateState = jest.fn();
const mockState = { user: { isAdmin: false, groups: [] }, urls: {}, scripts: [] };
jest.mock("../AppContext", () => ({
  useAppContext: () => ({
    state: mockState,
    updateState: mockUpdateState,
    loadOmeroTreeData: jest.fn(() => Promise.resolve()),
    loadFolderData: jest.fn(),
    loadGroups: jest.fn(),
    loadWorkflows: jest.fn(),
    loadBiomeroConfig: jest.fn(),
    loadScripts: jest.fn(),
  }),
}));
jest.mock("../shared/useDashboard", () => () => ({ iframeUrl: "", error: null, retry: jest.fn() }));
jest.mock("../shared/components/GroupSelect", () => () => <div>Group select</div>);
jest.mock("../shared/components/SlurmStatusIndicator", () => () => null);
jest.mock("./components/RunPanel", () => () => <div>Run panel</div>);
jest.mock("./components/SettingsForm", () => () => <div>Settings</div>);
jest.mock("./components/TabContainer", () => () => <div>Admin tabs</div>);
jest.mock("./components/WorkflowStatus", () => () => <div>Native workflow status</div>);

const openStatus = () => fireEvent.click(screen.getByRole("tab", { name: /Status/ }));

test("the Status tab is native unless Metabase is switched on", () => {
  document.body.innerHTML = '<div id="root" data-is-admin="false"></div>';
  render(<BiomeroApp />);
  openStatus();
  expect(screen.getByText("Native workflow status")).toBeInTheDocument();
  expect(screen.queryByTitle("Metabase dashboard")).not.toBeInTheDocument();
});

test("the Status tab shows the Metabase dashboard in metabase mode", () => {
  document.body.innerHTML = '<div id="root" data-is-admin="false" data-status-dashboard="metabase" data-metabase-url="http://mb"></div>';
  render(<BiomeroApp />);
  openStatus();
  expect(screen.getByTitle("Metabase dashboard")).toBeInTheDocument();
  expect(screen.queryByText("Native workflow status")).not.toBeInTheDocument();
});
