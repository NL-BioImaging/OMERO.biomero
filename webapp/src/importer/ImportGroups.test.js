// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { fireEvent, render, screen, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import { useAppContext } from "../AppContext";
import ImporterApp from "./ImporterApp";

jest.mock("../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../shared/useDashboard", () => () => ({ iframeUrl: "", error: null, retry: jest.fn() }));
jest.mock("../shared/components/OmeroDataBrowser", () => () => null);
jest.mock("./components/FileBrowser", () => () => null);
jest.mock("./components/AdminPanel", () => () => null);
jest.mock("./components/MetadataForms", () => () => null);
jest.mock("./components/NewContainerOverlay", () => () => null);
jest.mock("./components/ResumableUploader", () => ({ group, groupId }) => (
  <div>{`Uploader for ${group} (${groupId})`}</div>
));

const NOT_MEMBER_WARNING = /not a member of the active group/;

// An administrator: the webclient lists every group, but the user is a
// member of only two of them.
const allGroups = [
  { id: 3, name: "Lab A" },
  { id: 5, name: "Lab B" },
  { id: 8, name: "Other lab" },
];
const memberGroups = [
  { id: 3, name: "Lab A" },
  { id: 5, name: "Lab B" },
];

const renderImporter = (activeGroupId) => {
  useAppContext.mockReturnValue({
    state: {
      user: {
        isAdmin: true,
        active_group_id: activeGroupId,
        groups: allGroups,
        member_of_groups: memberGroups,
      },
      urls: { dashboard_imports: "" },
      config: { UPLOADER: { enabled: true } },
      groupFolderMappings: { 3: { folder: "root" }, 8: { folder: "root" } },
      omeroFileTreeData: null,
      localFileTreeData: null,
      omeroFileTreeSelection: [],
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
  });
  return render(<ImporterApp />);
};

beforeEach(() => {
  document.body.innerHTML = '<div id="root" data-metabase-url="" data-is-admin="true"></div>';
});

test("group selector offers only the groups the user is a member of", async () => {
  renderImporter(3);
  fireEvent.click(screen.getByRole("button", { name: "Lab A" }));
  const options = await screen.findAllByRole("option");
  expect(options.map((option) => option.textContent)).toEqual(["Lab A", "Lab B"]);
});

test("import panel is replaced by a warning when the active group is not a member group", () => {
  renderImporter(8);
  expect(screen.getByText(NOT_MEMBER_WARNING)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Add to import queue/ })).not.toBeInTheDocument();
  expect(screen.queryByText("Create new dataset")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Select an option..." })).toBeInTheDocument();
});

test("import panel is shown for a member group", () => {
  renderImporter(3);
  expect(screen.queryByText(NOT_MEMBER_WARNING)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Add to import queue/ })).toBeInTheDocument();
});

test("upload tab uploads into the active member group and refuses other groups", () => {
  const view = renderImporter(3);
  fireEvent.click(screen.getByRole("tab", { name: /Upload/ }));
  expect(screen.getByText("Uploader for Lab A (3)")).toBeInTheDocument();
  view.unmount();

  renderImporter(8);
  fireEvent.click(screen.getByRole("tab", { name: /Upload/ }));
  const uploadPanel = screen.getByRole("tabpanel");
  expect(within(uploadPanel).getByText(NOT_MEMBER_WARNING)).toBeInTheDocument();
  expect(screen.queryByText(/Uploader for/)).not.toBeInTheDocument();
});
