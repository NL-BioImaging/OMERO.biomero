import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useAppContext } from "../AppContext";
import ImporterApp from "./ImporterApp";

jest.mock("../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../shared/useDashboard", () => () => ({ iframeUrl: "", error: null, retry: jest.fn() }));
jest.mock("../shared/components/OmeroDataBrowser", () => () => null);
jest.mock("../shared/components/GroupSelect", () => () => null);
jest.mock("./components/FileBrowser", () => () => null);
jest.mock("./components/AdminPanel", () => () => null);
jest.mock("./components/MetadataForms", () => () => null);
jest.mock("./components/ResumableUploader", () => () => null);
jest.mock("./components/NewContainerOverlay", () => ({ isNewContainerOverlayOpen, newContainerType }) =>
  isNewContainerOverlayOpen ? <div data-testid="new-container-type">{newContainerType}</div> : null);

const renderImporter = () => {
  useAppContext.mockReturnValue({
    state: {
      user: {
        isAdmin: false, active_group_id: 3, groups: [{ id: 3, name: "Lab A" }],
        member_of_groups: [{ id: 3, name: "Lab A" }],
      },
      urls: { dashboard_imports: "" },
      config: { UPLOADER: { enabled: true } },
      groupFolderMappings: { 3: { folder: "root" } },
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

// Click every "new container" button of the visible panel, left to right, and
// return its accessible name and the container type it opens the create dialog for.
const containerButtonsInOrder = () =>
  within(screen.getByRole("tabpanel"))
    .getAllByRole("button", { name: /^Create new / })
    .map((button) => {
      fireEvent.click(button);
      return [button.getAttribute("aria-label"), screen.getByTestId("new-container-type").textContent];
    });

beforeEach(() => {
  document.body.innerHTML = '<div id="root" data-metabase-url="" data-is-admin="false"></div>';
});

// Follow OMERO's hierarchy: a project holds datasets, so it comes first.
test.each(["Import", "Upload"])("%s panel offers new project, dataset, screen in that order", (tab) => {
  renderImporter();
  fireEvent.click(screen.getByRole("tab", { name: tab }));
  expect(containerButtonsInOrder()).toEqual([
    ["Create new project", "project"],
    ["Create new dataset", "dataset"],
    ["Create new screen", "screen"],
  ]);
});
