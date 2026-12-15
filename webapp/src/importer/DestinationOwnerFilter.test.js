// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import { useAppContext } from "../AppContext";
import { fetchGroupMembers } from "../apiService";
import ImporterApp from "./ImporterApp";

jest.mock("../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../apiService", () => ({
  ALL_OWNERS: -1,
  fetchGroupMembers: jest.fn(),
}));
jest.mock("../shared/useDashboard", () => () => ({ iframeUrl: "", error: null, retry: jest.fn() }));
jest.mock("../shared/components/OmeroDataBrowser", () => () => <div>OMERO tree</div>);
jest.mock("../shared/components/GroupSelect", () => () => null);
jest.mock("./components/FileBrowser", () => () => null);
jest.mock("./components/AdminPanel", () => () => null);
jest.mock("./components/MetadataForms", () => () => null);
jest.mock("./components/NewContainerOverlay", () => () => null);
jest.mock("./components/ResumableUploader", () => () => null);

const ME = 7;
const LAB_A = 3;

const renderImporter = async () => {
  const context = {
    state: {
      user: {
        USER: { id: ME },
        isAdmin: false,
        active_group_id: LAB_A,
        groups: [{ id: LAB_A, name: "Lab A" }],
        member_of_groups: [{ id: LAB_A, name: "Lab A" }],
      },
      urls: { dashboard_imports: "" },
      config: { UPLOADER: { enabled: true } },
      groupFolderMappings: { [LAB_A]: { folder: "root" } },
      omeroFileTreeData: { root: { index: "root", children: [] } },
      localFileTreeData: null,
      omeroFileTreeSelection: ["dataset-1"],
      localFileTreeSelection: [],
    },
    updateState: jest.fn(),
    loadOmeroTreeData: jest.fn(),
    loadFolderData: jest.fn(),
    loadGroups: jest.fn(),
    loadGroupMappings: jest.fn(),
    uploadSelectedData: jest.fn(),
    createNewContainer: jest.fn(),
    toaster: { show: jest.fn() },
    loadBiomeroConfig: jest.fn(),
    apiLoading: false,
  };
  useAppContext.mockReturnValue(context);
  render(<ImporterApp />);
  // Wait for the group members behind the owner filter.
  await act(() => fetchGroupMembers.mock.results.at(-1).value);
  return context;
};

const chooseOwner = async (name) => {
  fireEvent.click(within(screen.getByRole("tabpanel")).getByRole("button", { name: /^Owner: / }));
  // Blueprint handles the click on the option's inner link, not on the item.
  const option = await screen.findByRole("option", { name });
  fireEvent.click(within(option).getByText(name));
};

beforeEach(() => {
  document.body.innerHTML = '<div id="root" data-metabase-url="" data-is-admin="false"></div>';
  window.sessionStorage.clear();
  fetchGroupMembers.mockResolvedValue({
    data: [{ "@id": 12, FirstName: "Zoe", LastName: "Visser", UserName: "zvisser" }],
  });
});

test("the destination tree lists the user's own data when the importer opens", async () => {
  const { loadOmeroTreeData } = await renderImporter();

  expect(loadOmeroTreeData.mock.calls).toEqual([[ME]]);
  expect(fetchGroupMembers).toHaveBeenCalledWith(LAB_A, expect.any(AbortSignal));
});

test("choosing another owner reloads the tree for that owner and clears the destination", async () => {
  const { loadOmeroTreeData, updateState } = await renderImporter();

  await chooseOwner("All members");

  expect(loadOmeroTreeData.mock.calls).toEqual([[ME], [-1]]);
  expect(updateState).toHaveBeenCalledWith({ omeroFileTreeSelection: [] });

  await chooseOwner("Zoe Visser");
  expect(loadOmeroTreeData).toHaveBeenLastCalledWith(12);
});

test("refreshing the tree keeps the chosen owner", async () => {
  const { loadOmeroTreeData } = await renderImporter();
  await chooseOwner("All members");

  // The refresh icon has no accessible name yet, so find it by its icon.
  // eslint-disable-next-line testing-library/no-node-access
  fireEvent.click(screen.getByRole("tabpanel").querySelector(".bp5-icon-refresh"));

  await waitFor(() => expect(loadOmeroTreeData.mock.calls).toEqual([[ME], [-1], [-1]]));
});

test("the upload panel filters its destination tree with the same owner", async () => {
  const { loadOmeroTreeData } = await renderImporter();
  await chooseOwner("All members");

  fireEvent.click(screen.getByRole("tab", { name: /Upload/ }));

  const uploadPanel = screen.getByRole("tabpanel");
  expect(within(uploadPanel).getByRole("button", { name: "Owner: All members" })).toBeInTheDocument();
  expect(loadOmeroTreeData.mock.calls).toEqual([[ME], [-1]]);
});
