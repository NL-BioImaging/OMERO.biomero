// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import "@testing-library/jest-dom";
import { fetchGroupMembers } from "../../apiService";
import DestinationOwnerSelect, { useDestinationOwner } from "./DestinationOwnerSelect";

jest.mock("../../apiService", () => ({
  ALL_OWNERS: -1,
  fetchGroupMembers: jest.fn(),
}));

const ME = 7;
const LAB_A = 3;
const LAB_B = 5;

// OMERO JSON API experimenters, unsorted, including the logged-in user.
const labAMembers = {
  data: [
    { "@id": 12, FirstName: "Zoe", LastName: "Visser", UserName: "zvisser" },
    { "@id": ME, FirstName: "Jan", LastName: "de Boer", UserName: "jdeboer" },
    { "@id": 9, FirstName: "", LastName: "", UserName: "imaging-robot" },
    { "@id": 4, FirstName: "Anna", LastName: "Bakker", UserName: "abakker" },
  ],
};

// Renders the hook through the component, as ImporterApp wires them.
const OwnerFilter = ({ groupId, onOwnerChange = () => {} }) => {
  const { ownerId, setOwnerId, ownerOptions, membersError } = useDestinationOwner(groupId, ME);
  return (
    <>
      <DestinationOwnerSelect
        options={ownerOptions}
        ownerId={ownerId}
        onChange={(newOwnerId) => {
          setOwnerId(newOwnerId);
          onOwnerChange(newOwnerId);
        }}
        membersError={membersError}
      />
      <output aria-label="tree owner">{ownerId}</output>
    </>
  );
};

const treeOwner = () => Number(screen.getByLabelText("tree owner").textContent);

// Waits until the latest member request has settled, failed requests included.
const membersLoaded = () =>
  act(() => fetchGroupMembers.mock.results.at(-1).value.catch(() => {}));

const renderLoadedFilter = async (props) => {
  const view = render(<OwnerFilter {...props} />);
  await membersLoaded();
  return view;
};

const openOwnerMenu = async () => {
  fireEvent.click(screen.getByRole("button", { name: /^Owner: / }));
  return screen.findAllByRole("option");
};

const offeredOwners = async () =>
  (await openOwnerMenu()).map((option) => option.textContent);

const chooseOwner = async (name) => {
  await openOwnerMenu();
  // Blueprint handles the click on the option's inner link, not on the item.
  fireEvent.click(within(screen.getByRole("option", { name })).getByText(name));
};

const rememberedOwnerKey = (groupId) => `omero_biomero.importer.destinationOwner.${groupId}`;

beforeEach(() => {
  window.sessionStorage.clear();
  fetchGroupMembers.mockReset();
  fetchGroupMembers.mockResolvedValue(labAMembers);
});

test("shows the user's own data by default", async () => {
  await renderLoadedFilter({ groupId: LAB_A });

  expect(treeOwner()).toBe(ME);
  expect(screen.getByRole("button", { name: "Owner: Me" })).toBeInTheDocument();
  expect(fetchGroupMembers).toHaveBeenCalledWith(LAB_A, expect.any(AbortSignal));
});

test("offers me, all members, then the other members by name", async () => {
  await renderLoadedFilter({ groupId: LAB_A });

  expect(await offeredOwners()).toEqual([
    "Me",
    "All members",
    "Anna Bakker",
    "imaging-robot",
    "Zoe Visser",
  ]);
});

test("choosing all members or another member changes the tree owner", async () => {
  const onOwnerChange = jest.fn();
  await renderLoadedFilter({ groupId: LAB_A, onOwnerChange });

  await chooseOwner("All members");
  expect(treeOwner()).toBe(-1);
  expect(screen.getByRole("button", { name: "Owner: All members" })).toBeInTheDocument();

  await chooseOwner("Zoe Visser");
  expect(treeOwner()).toBe(12);
  expect(onOwnerChange.mock.calls).toEqual([[-1], [12]]);
});

test("finds members by part of their name", async () => {
  await renderLoadedFilter({ groupId: LAB_A });
  await openOwnerMenu();

  fireEvent.change(screen.getByPlaceholderText("Find a member..."), { target: { value: " VIS" } });

  expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual(["Zoe Visser"]);
});

test("remembers the choice per group for the browser session", async () => {
  let view = await renderLoadedFilter({ groupId: LAB_A });
  await chooseOwner("Anna Bakker");
  view.unmount();

  // Reopening the importer in the same group restores the choice ...
  view = render(<OwnerFilter groupId={LAB_A} />);
  expect(treeOwner()).toBe(4);
  await membersLoaded();
  expect(screen.getByRole("button", { name: "Owner: Anna Bakker" })).toBeInTheDocument();
  view.unmount();

  // ... while another group starts at the user's own data.
  fetchGroupMembers.mockResolvedValue({ data: [] });
  await renderLoadedFilter({ groupId: LAB_B });
  expect(treeOwner()).toBe(ME);
});

test("falls back to the user's own data when the remembered member left the group", async () => {
  window.sessionStorage.setItem(rememberedOwnerKey(LAB_A), "99");

  render(<OwnerFilter groupId={LAB_A} />);
  expect(treeOwner()).toBe(99);

  await membersLoaded();
  expect(treeOwner()).toBe(ME);
});

test("names a remembered member as loading until the members are loaded", async () => {
  window.sessionStorage.setItem(rememberedOwnerKey(LAB_A), "12");

  render(<OwnerFilter groupId={LAB_A} />);
  expect(screen.getByRole("button", { name: "Owner: Loading members..." })).toBeInTheDocument();

  await membersLoaded();
  expect(treeOwner()).toBe(12);
  expect(screen.getByRole("button", { name: "Owner: Zoe Visser" })).toBeInTheDocument();
});

test("falls back to the user's own data when the members of a remembered member's group cannot be loaded", async () => {
  const warn = jest.spyOn(console, "warn").mockImplementation(() => {});
  window.sessionStorage.setItem(rememberedOwnerKey(LAB_A), "12");
  fetchGroupMembers.mockRejectedValue(new Error("Network Error"));

  await renderLoadedFilter({ groupId: LAB_A });

  expect(treeOwner()).toBe(ME);
  expect(screen.getByRole("button", { name: "Owner: Me" })).toBeInTheDocument();
  warn.mockRestore();
});

test("keeps a remembered all-members choice when the members cannot be loaded", async () => {
  const warn = jest.spyOn(console, "warn").mockImplementation(() => {});
  window.sessionStorage.setItem(rememberedOwnerKey(LAB_A), "-1");
  fetchGroupMembers.mockRejectedValue(new Error("Network Error"));

  await renderLoadedFilter({ groupId: LAB_A });

  expect(treeOwner()).toBe(-1);
  warn.mockRestore();
});

test("keeps a remembered all-members choice once the members are loaded", async () => {
  window.sessionStorage.setItem(rememberedOwnerKey(LAB_A), "-1");

  await renderLoadedFilter({ groupId: LAB_A });

  expect(treeOwner()).toBe(-1);
});

test("still offers me and all members when the group members cannot be loaded", async () => {
  const warn = jest.spyOn(console, "warn").mockImplementation(() => {});
  fetchGroupMembers.mockRejectedValue(new Error("Network Error"));

  await renderLoadedFilter({ groupId: LAB_A });

  expect(screen.getByText("Other members could not be loaded.")).toBeInTheDocument();
  expect(await offeredOwners()).toEqual(["Me", "All members"]);
  warn.mockRestore();
});

test("stops loading the members when the filter is removed", () => {
  fetchGroupMembers.mockReturnValue(new Promise(() => {}));
  const view = render(<OwnerFilter groupId={LAB_A} />);
  const signal = fetchGroupMembers.mock.calls[0][1];

  view.unmount();

  expect(signal.aborted).toBe(true);
});

test("starts at the default when session storage is unavailable", async () => {
  const warn = jest.spyOn(console, "warn").mockImplementation(() => {});
  const getItem = jest.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });

  await renderLoadedFilter({ groupId: LAB_A });

  expect(treeOwner()).toBe(ME);
  getItem.mockRestore();
  warn.mockRestore();
});
