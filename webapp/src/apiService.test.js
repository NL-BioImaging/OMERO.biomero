// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import axios from "axios";
import { getDjangoConstants } from "./constants";
import { ALL_OWNERS, fetchGroupMembers, fetchomeroFileTreeData } from "./apiService";

jest.mock("axios");
jest.mock("./constants", () => ({ getDjangoConstants: jest.fn() }));

const WEBCLIENT_SELECTED_USER = 5;

beforeEach(() => {
  axios.mockReset();
  axios.mockResolvedValue({ data: {} });
  getDjangoConstants.mockReturnValue({
    user: { active_user: { id: WEBCLIENT_SELECTED_USER }, active_group_id: 3 },
    urls: { tree_top_level: "/webclient/api/containers/", api_base: "/api/v0/" },
  });
});

const requestedTreeOwner = () => axios.mock.calls[0][0].params.id;

test("the OMERO tree lists the requested owner's containers", async () => {
  await fetchomeroFileTreeData(12);

  expect(axios.mock.calls[0][0].url).toBe(`${window.location.origin}/webclient/api/containers/`);
  expect(requestedTreeOwner()).toBe(12);
  expect(axios.mock.calls[0][0].params.group).toBe(3);
});

test("the OMERO tree lists every member's containers for all owners", async () => {
  await fetchomeroFileTreeData(ALL_OWNERS);

  expect(requestedTreeOwner()).toBe(-1);
});

test("without an owner the OMERO tree follows the user selected in the webclient", async () => {
  await fetchomeroFileTreeData();

  expect(requestedTreeOwner()).toBe(WEBCLIENT_SELECTED_USER);
});

test("group members come from the OMERO JSON API in one large page", async () => {
  const signal = new AbortController().signal;

  await fetchGroupMembers(3, signal);

  const request = axios.mock.calls[0][0];
  expect(request.url).toBe(`${window.location.origin}/api/v0/m/experimentergroups/3/experimenters/`);
  expect(request.params).toEqual({ limit: 500 });
  expect(request.signal).toBe(signal);
});
