// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { Button, Callout, NonIdealState, Spinner } from "@blueprintjs/core";
import MonitorTable from "./MonitorTable";
import { HistoryPager } from "./HistoryFilters";

/**
 * The table of a history list with its loading, error, empty and stale states.
 *
 * @param {object} list - the result of useHistoryList
 * @param {string} itemsKey - the response field that holds the rows
 * @param {Function} renderRow - (item) => a <tr> keyed by the item's ID
 * @param {Function} onPage - (patch) => void, receives the new offset
 */
export default function HistoryList({ list, itemsKey, columns, storageKey, renderRow, emptyText, onPage }) {
  const { data, loading, error, stale, reload } = list;
  if (error) {
    return <Callout intent="danger" icon="error" title="Unavailable">
      {error} <Button minimal intent="danger" icon="refresh" onClick={reload}>Retry</Button>
    </Callout>;
  }
  if (!data) return <Spinner size={24} aria-label="Loading" />;
  const items = data[itemsKey];
  return <>
    {stale && <Callout intent="warning" icon="warning-sign" compact className="mb-2" role="status">
      The list could not be refreshed. The rows below are the last ones received.
      <Button minimal small icon="refresh" onClick={reload}>Retry</Button>
    </Callout>}
    {items.length ? (
      <MonitorTable key={columns.map(column => column.key).join()} columns={columns} storageKey={storageKey}>
        {items.map(renderRow)}
      </MonitorTable>
    ) : <NonIdealState icon="search" title="Nothing found" description={emptyText} />}
    <div className="flex items-center justify-end gap-2">
      {loading && <Spinner size={16} aria-label="Updating" />}
      <HistoryPager offset={data.offset} shown={items.length} total={data.total} hasMore={data.has_more} onChange={onPage} />
    </div>
  </>;
}
