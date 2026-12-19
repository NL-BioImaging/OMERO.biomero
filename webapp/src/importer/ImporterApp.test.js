// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import ImporterApp from "./ImporterApp";

const mockState = {
  user: {
    active_group_id: 7, isAdmin: false, groups: [{ id: 7, name: "lab" }],
    member_of_groups: [{ id: 7, name: "lab" }],
  },
  // No group folder mapping for the active group.
  groupFolderMappings: {},
  config: { UPLOADER: { enabled: true, upload_to_group_folder: true } },
  omeroFileTreeData: {},
  omeroFileTreeSelection: [],
  localFileTreeData: null,
  localFileTreeSelection: [],
  urls: {},
};
jest.mock("../AppContext", () => ({
  useAppContext: () => ({
    state: mockState,
    updateState: jest.fn(),
    loadOmeroTreeData: jest.fn(),
    loadFolderData: jest.fn(),
    loadGroups: jest.fn(),
    loadGroupMappings: jest.fn(),
    loadBiomeroConfig: jest.fn(),
    uploadSelectedData: jest.fn(),
    createNewContainer: jest.fn(),
    toaster: { show: jest.fn() },
    apiLoading: false,
  }),
}));
jest.mock("../shared/useDashboard", () => () => ({ iframeUrl: "", error: null, retry: jest.fn() }));
jest.mock("../shared/components/OmeroDataBrowser", () => () => <div>OMERO browser</div>);
jest.mock("../shared/components/GroupSelect", () => () => <div>Group select</div>);
jest.mock("./components/FileBrowser", () => () => <div>File browser</div>);
jest.mock("./components/ResumableUploader", () => () => <div>Uploader</div>);
jest.mock("./components/AdminPanel", () => () => <div>Admin panel</div>);
jest.mock("./components/ImportMonitor", () => () => <div>Native import monitor</div>);
jest.mock("./components/NewContainerOverlay", () => () => null);
jest.mock("./components/MetadataForms", () => () => null);

const IMPORT_WARNING =
  "The currently selected group has no group folder to import from. Switch to a " +
  "different group, or ask your OMERO administrator to add a group folder mapping for this group.";
const UPLOAD_WARNING =
  "Uploads are saved in the group folder, but the currently selected group has none. Switch to " +
  "a different group, or ask your OMERO administrator to add a group folder mapping for this group.";

beforeEach(() => {
  // ImporterApp reads the Metabase and admin attributes from the page's root element.
  document.body.innerHTML = '<div id="root" data-is-admin="false"></div>';
});

test("each tab explains a missing group folder in its own terms", () => {
  render(<ImporterApp />);
  expect(screen.getByText(IMPORT_WARNING)).toBeInTheDocument();
  expect(screen.queryByText(UPLOAD_WARNING)).not.toBeInTheDocument();
  expect(screen.queryByText(/upload folder/)).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("tab", { name: /Upload/ }));
  expect(screen.getByText(UPLOAD_WARNING)).toBeInTheDocument();
  expect(screen.queryByText("Uploader")).not.toBeInTheDocument();
});

test("the Monitor tab is native unless Metabase is switched on", () => {
  render(<ImporterApp />);
  fireEvent.click(screen.getByRole("tab", { name: /Monitor/ }));
  expect(screen.getByText("Native import monitor")).toBeInTheDocument();
  expect(screen.queryByTitle("Metabase dashboard")).not.toBeInTheDocument();
});

test("the Monitor tab shows the Metabase dashboard in metabase mode", () => {
  document.body.innerHTML = '<div id="root" data-is-admin="false" data-status-dashboard="metabase" data-metabase-url="http://mb"></div>';
  render(<ImporterApp />);
  fireEvent.click(screen.getByRole("tab", { name: /Monitor/ }));
  expect(screen.getByTitle("Metabase dashboard")).toBeInTheDocument();
  expect(screen.queryByText("Native import monitor")).not.toBeInTheDocument();
});
