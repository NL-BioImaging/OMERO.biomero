// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { act, render, screen } from "@testing-library/react";
import { AppProvider, useAppContext } from "./AppContext";
import { fetchomeroFileTreeData } from "./apiService";

jest.mock("./apiService", () => ({
  ...jest.requireActual("./apiService"),
  fetchomeroFileTreeData: jest.fn(),
}));

const deferred = () => {
  let resolve;
  const promise = new Promise((resolvePromise) => { resolve = resolvePromise; });
  return { promise, resolve };
};

const treeOf = (projectName) => ({ projects: [{ id: 1, name: projectName }] });

let context;
const CaptureContext = () => {
  context = useAppContext();
  return <output aria-label="top project">{context.state.omeroFileTreeData?.["project-1"]?.data}</output>;
};

beforeEach(() => {
  window.WEBCLIENT = {
    USER: { id: 7, username: "jdeboer" },
    active_user: { id: 7 },
    active_group_id: 3,
    URLS: {},
    UI: {},
  };
});

afterEach(() => { delete window.WEBCLIENT; });

test("loading the tree for an owner passes that owner on", async () => {
  fetchomeroFileTreeData.mockResolvedValue(treeOf("Mine"));
  render(<AppProvider><CaptureContext /></AppProvider>);

  await act(() => context.loadOmeroTreeData(-1));

  expect(fetchomeroFileTreeData).toHaveBeenCalledWith(-1);
  expect(screen.getByLabelText("top project")).toHaveTextContent("Mine");
});

test("a slower tree response for an earlier owner does not replace the later one", async () => {
  const debug = jest.spyOn(console, "debug").mockImplementation(() => {});
  const myTree = deferred();
  const everyonesTree = deferred();
  fetchomeroFileTreeData.mockReturnValueOnce(myTree.promise).mockReturnValueOnce(everyonesTree.promise);
  render(<AppProvider><CaptureContext /></AppProvider>);

  let myLoad;
  let everyonesLoad;
  act(() => {
    myLoad = context.loadOmeroTreeData(7);
    everyonesLoad = context.loadOmeroTreeData(-1);
  });
  await act(async () => {
    everyonesTree.resolve(treeOf("Everyone's"));
    await everyonesLoad;
    myTree.resolve(treeOf("Mine"));
    await myLoad;
  });

  expect(screen.getByLabelText("top project")).toHaveTextContent("Everyone's");
  debug.mockRestore();
});
