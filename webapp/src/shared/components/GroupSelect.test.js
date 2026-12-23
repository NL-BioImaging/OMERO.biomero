// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import { useAppContext } from "../../AppContext";
import GroupSelect from "./GroupSelect";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));

const webclientGroups = [
  { id: 3, name: "Lab A" },
  { id: 8, name: "Other lab" },
];

beforeEach(() => {
  useAppContext.mockReturnValue({
    state: { user: { active_group_id: 8, groups: webclientGroups } },
  });
});

const optionNames = async () =>
  (await screen.findAllByRole("option")).map((option) => option.textContent);

test("offers the webclient group list when no groups are given", async () => {
  render(<GroupSelect />);
  fireEvent.click(screen.getByRole("button", { name: "Other lab" }));
  expect(await optionNames()).toEqual(["Lab A", "Other lab"]);
});

test("offers only the given groups", async () => {
  render(<GroupSelect groups={[{ id: 3, name: "Lab A" }]} />);
  fireEvent.click(screen.getByRole("button", { name: "Select an option..." }));
  expect(await optionNames()).toEqual(["Lab A"]);
});
