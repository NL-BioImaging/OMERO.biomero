// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { useCallback, useEffect, useState } from "react";
import { Button, MenuItem } from "@blueprintjs/core";
import { Select } from "@blueprintjs/select";
import { ALL_OWNERS, fetchGroupMembers } from "../../apiService";

// Remembered per group for the browser session, as OMERO.web remembers the
// user chosen in its own owner menu.
const OWNER_STORAGE_KEY_PREFIX = "omero_biomero.importer.destinationOwner.";
const MY_DATA_LABEL = "Me";
const ALL_OWNERS_LABEL = "All members";
// Shown while a remembered member is not yet among the loaded options.
const LOADING_OWNER_LABEL = "Loading members...";

const ownerStorageKey = (groupId) => `${OWNER_STORAGE_KEY_PREFIX}${groupId}`;

// Session storage can be unavailable (privacy settings); the filter then
// simply starts at the default each time.
const readRememberedOwner = (groupId) => {
  try {
    const rememberedOwner = window.sessionStorage.getItem(ownerStorageKey(groupId));
    return rememberedOwner === null ? null : Number(rememberedOwner);
  } catch (error) {
    console.warn("Cannot read the remembered destination owner:", error);
    return null;
  }
};

const rememberOwner = (groupId, ownerId) => {
  try {
    window.sessionStorage.setItem(ownerStorageKey(groupId), String(ownerId));
  } catch (error) {
    console.warn("Cannot remember the destination owner:", error);
  }
};

const memberName = (experimenter) =>
  [experimenter.FirstName, experimenter.LastName].filter(Boolean).join(" ") ||
  experimenter.UserName;

const toSortedMembers = (experimenters) =>
  experimenters
    .map((experimenter) => ({ id: experimenter["@id"], name: memberName(experimenter) }))
    .sort((left, right) => left.name.localeCompare(right.name));

// Keeps an owner the menu can offer; any other falls back to the user's own data.
const offeredOwnerOrMine = (ownerId, userId, groupMembers) => {
  const ownerOffered =
    ownerId === userId ||
    ownerId === ALL_OWNERS ||
    groupMembers.some((member) => member.id === ownerId);
  if (!ownerOffered) {
    console.debug("Remembered destination owner is not offered; showing your own data");
  }
  return ownerOffered ? ownerId : userId;
};

/**
 * Owner whose projects, datasets and screens the import destination tree
 * lists: the user's own by default, another member's or everyone's.
 *
 * @param {number} groupId Active OMERO group.
 * @param {number} userId The logged-in user.
 * @returns {{ownerId: number, setOwnerId: Function, ownerOptions: Array,
 *   membersError: string|null}} The chosen owner, a setter that remembers
 *   it, the options to offer and why the member list is missing, if it is.
 */
export const useDestinationOwner = (groupId, userId) => {
  const [ownerId, setOwnerIdState] = useState(
    () => readRememberedOwner(groupId) ?? userId
  );
  const [members, setMembers] = useState([]);
  const [membersError, setMembersError] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchGroupMembers(groupId, controller.signal)
      .then((response) => {
        const groupMembers = toSortedMembers(response.data || []);
        setMembers(groupMembers);
        setMembersError(null);
        // A remembered member may have left the group since.
        setOwnerIdState((currentOwnerId) =>
          offeredOwnerOrMine(currentOwnerId, userId, groupMembers)
        );
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        console.warn("Cannot load the group members for the owner filter:", error);
        setMembersError("Other members could not be loaded.");
        // Without the member list a remembered member cannot be offered.
        setOwnerIdState((currentOwnerId) => offeredOwnerOrMine(currentOwnerId, userId, []));
      });
    return () => controller.abort();
  }, [groupId, userId]);

  const setOwnerId = useCallback(
    (newOwnerId) => {
      rememberOwner(groupId, newOwnerId);
      setOwnerIdState(newOwnerId);
    },
    [groupId]
  );

  const ownerOptions = [
    { id: userId, name: MY_DATA_LABEL },
    { id: ALL_OWNERS, name: ALL_OWNERS_LABEL },
    ...members.filter((member) => member.id !== userId),
  ];

  return { ownerId, setOwnerId, ownerOptions, membersError };
};

const ownerMatchesQuery = (query, owner) =>
  owner.name.toLowerCase().includes(query.trim().toLowerCase());

const renderOwnerOption = (owner, { handleClick, handleFocus, modifiers }) => {
  if (!modifiers.matchesPredicate) return null;
  return (
    <MenuItem
      active={modifiers.active}
      key={owner.id}
      onClick={handleClick}
      onFocus={handleFocus}
      roleStructure="listoption"
      text={owner.name}
      className="text-sm"
    />
  );
};

// Filters the import destination tree by owner, like OMERO.web's owner menu.
const DestinationOwnerSelect = ({ options, ownerId, onChange, membersError }) => {
  const selectedOwner = options.find((owner) => owner.id === ownerId);
  const selectedOwnerName = selectedOwner?.name ?? LOADING_OWNER_LABEL;

  return (
    <div className="flex items-center mt-2">
      <span className="text-sm mr-2">Owner</span>
      <Select
        items={options}
        itemRenderer={renderOwnerOption}
        itemPredicate={ownerMatchesQuery}
        onItemSelect={(owner) => onChange(owner.id)}
        activeItem={selectedOwner}
        inputProps={{ placeholder: "Find a member..." }}
        noResults={
          <MenuItem disabled text="No matching members." roleStructure="listoption" />
        }
        popoverProps={{ minimal: true }}
      >
        <Button
          small
          text={selectedOwnerName}
          rightIcon="double-caret-vertical"
          aria-label={`Owner: ${selectedOwnerName}`}
        />
      </Select>
      {membersError && (
        <span className="text-sm ml-2 bp5-text-muted">{membersError}</span>
      )}
    </div>
  );
};

export default DestinationOwnerSelect;
