// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useEffect, useState } from "react";
import { Button, HTMLSelect, InputGroup, Switch } from "@blueprintjs/core";
import DateFilterControl from "./DateFilterControl";
import { createDateFilter } from "../dateFilters";

export const PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 300;
const MAX_SEARCH_LENGTH = 128;

export const defaultFilters = () => ({
  q: "", offset: 0, date: createDateFilter("last_30_days"), allGroups: false, allUsers: false, user: "", status: "all",
});

/**
 * The query to send now. A preset such as "Today" is resolved again for every request, so a page
 * left open past midnight keeps asking for the current range; `date_preset` is not sent.
 */
export const freshParams = ({ date_preset: preset, ...params }) => {
  if (preset && preset !== "custom" && preset !== "all") {
    const { dateFrom, dateTo } = createDateFilter(preset, params.date_mode);
    return { ...params, date_from: dateFrom || undefined, date_to: dateTo || undefined };
  }
  return params;
};

/** The filters as the history endpoints expect them. */
export const filtersToParams = filters => ({
  q: filters.q || undefined,
  offset: filters.offset,
  limit: PAGE_SIZE,
  date_from: filters.date.dateFrom || undefined,
  date_to: filters.date.dateTo || undefined,
  date_mode: filters.date.dateMode,
  date_preset: filters.date.preset,
  group: filters.allGroups ? "all" : "current",
  scope: filters.allUsers ? "all" : "mine",
  user: filters.allUsers && filters.user ? filters.user : undefined,
  status: filters.status,
});

/**
 * The filter bar of the Monitor and Status pages. `onChange(patch)` receives
 * the changed filters; the page resets paging when it merges them.
 *
 * @param {Array} statusOptions - [{value, label}] for the status filter, if the list has one
 * @param {boolean} isAdmin - administrators may switch to all users; the server enforces it too
 */
export default function HistoryFilters({ filters, onChange, isAdmin, statusOptions, searchLabel }) {
  const [text, setText] = useState(filters.q);
  useEffect(() => {
    if (text === filters.q) return undefined;
    const timer = setTimeout(() => onChange({ q: text }), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [text, filters.q, onChange]);
  return (
    <div className="flex flex-wrap items-center gap-3 mb-3">
      <InputGroup leftIcon="search" aria-label={searchLabel} placeholder={searchLabel} maxLength={MAX_SEARCH_LENGTH}
        value={text} onChange={event => setText(event.target.value)}
        rightElement={text ? <Button minimal icon="cross" aria-label="Clear search" onClick={() => setText("")} /> : undefined} />
      <DateFilterControl value={filters.date} onChange={date => onChange({ date })} />
      {statusOptions && <HTMLSelect aria-label="Status" options={statusOptions} value={filters.status}
        onChange={event => onChange({ status: event.target.value })} />}
      <Switch className="mb-0" labelElement={<span className="text-sm font-normal">All my groups</span>} checked={filters.allGroups}
        onChange={event => onChange({ allGroups: event.target.checked })} />
      {isAdmin && <Switch className="mb-0" labelElement={<span className="text-sm font-normal">All users</span>} checked={filters.allUsers}
        onChange={event => onChange({ allUsers: event.target.checked, user: "" })} />}
      {isAdmin && filters.allUsers && <InputGroup aria-label="Filter by user name" placeholder="User name (Enter)"
        maxLength={MAX_SEARCH_LENGTH} defaultValue={filters.user}
        onKeyDown={event => event.key === "Enter" && event.target.blur()}
        onBlur={event => event.target.value.trim() !== filters.user && onChange({ user: event.target.value.trim() })} />}
    </div>
  );
}

/** Previous and next page buttons with the range shown. */
export function HistoryPager({ offset, shown, total, hasMore, onChange }) {
  return (
    <div className="flex items-center justify-end gap-2 mt-3">
      <span className="text-xs bp5-text-muted">{shown ? `${offset + 1}-${offset + shown} of ${total}` : "0 of 0"}</span>
      <Button small icon="chevron-left" aria-label="Previous page" disabled={offset === 0}
        onClick={() => onChange({ offset: Math.max(0, offset - PAGE_SIZE) })} />
      <Button small icon="chevron-right" aria-label="Next page" disabled={!hasMore}
        onClick={() => onChange({ offset: offset + PAGE_SIZE })} />
    </div>
  );
}
