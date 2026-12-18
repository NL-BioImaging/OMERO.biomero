// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useMemo, useState } from "react";
import { Button, Drawer, H4, Tag, Tooltip } from "@blueprintjs/core";
import { fetchImportHistory } from "../../apiService";
import HistoryFilters, { defaultFilters, filtersToParams } from "../../shared/components/HistoryFilters";
import HistoryList from "../../shared/components/HistoryList";
import { objectUrl, startedLabel, workflowSearchUrl } from "../../shared/historyFormat";
import useHistoryList from "../../shared/useHistoryList";
import LiveElapsed from "../../shared/components/LiveElapsed";
import ImportDetail from "./ImportDetail";
import { ImportStageTag, isFinalStage, stageRowTint } from "./ImportStageTag";

const ORIGIN_LABELS = { import: "Import", upload: "Upload", workflow: "Workflow" };
const column = (key, label, width, minWidth = 80) => ({ key, label, width, minWidth });

/** Import > Monitor: the user's import orders, refreshed while the tab is open. */
export default function ImportMonitor({ active, isAdmin }) {
  const [filters, setFilters] = useState(defaultFilters);
  const [openUuid, setOpenUuid] = useState(null);
  const changeFilters = useCallback((patch) => setFilters(previous => ({ ...previous, offset: 0, ...patch })), []);
  // The server follows the group selected at the top; switching it reloads the page.
  const params = useMemo(() => filtersToParams(filters), [filters]);
  const list = useHistoryList(fetchImportHistory, params, active);
  const showGroup = filters.allGroups || filters.allUsers;
  const columns = useMemo(() => [
    column("stage", "Status", 170, 120), column("uuid", "Import ID", 110), column("files", "Files", 230, 120),
    column("destination", "Destination", 150), column("origin", "Origin", 90),
    column("started", "Started", 160, 110), column("elapsed", "Elapsed", 90),
    ...(filters.allUsers ? [column("user", "User", 110)] : []),
    ...(showGroup ? [column("group", "Group", 110)] : []),
    column("actions", "", 90, 70),
  ], [filters.allUsers, showGroup]);

  const renderRow = order => {
    const final = isFinalStage(order.stage);
    const destinationLink = order.destination && objectUrl(order.destination.type, order.destination.id);
    return <tr key={order.uuid} className={stageRowTint(order.stage)}>
      <td><ImportStageTag stage={order.stage} /></td>
      <td><Tooltip content="Import ID. Search OMERO for the results of this import." hoverOpenDelay={300}>
        <a href={workflowSearchUrl(order.uuid)} target="_blank" rel="noopener noreferrer" className="font-mono text-xs">{order.uuid.slice(0, 8)}</a>
      </Tooltip></td>
      <td className="truncate" title={order.first_file}>
        {order.first_file}{order.file_count > 1 && <Tag minimal round className="ml-1">+{order.file_count - 1}</Tag>}
      </td>
      <td>{destinationLink ? <a href={destinationLink} target="_blank" rel="noopener noreferrer">{order.destination_type} {order.destination_id}</a>
        : `${order.destination_type} ${order.destination_id}`}</td>
      <td>{ORIGIN_LABELS[order.origin] || order.origin}</td>
      <td>{startedLabel(order.started)}</td>
      <td><LiveElapsed started={order.started} ended={final ? order.updated : null} active={active} /></td>
      {filters.allUsers && <td className="truncate">{order.user_name}</td>}
      {showGroup && <td className="truncate">{order.group_name}</td>}
      <td><Button small minimal icon="list-detail-view" onClick={() => setOpenUuid(order.uuid)}
        aria-label={`Details of import ${order.uuid.slice(0, 8)}`}>Details</Button></td>
    </tr>;
  };

  return (
    <div className="max-h-[calc(100vh-225px)] overflow-y-auto">
      <H4>Monitor</H4>
      <div className="bp5-form-group">
        <div className="bp5-form-content">
          <div className="bp5-form-helper-text">
            Follow your imports as they run, or browse earlier ones. Open the details of an import to see its files and,
            when it failed, what went wrong.
          </div>
          <div className="bp5-form-helper-text">
            Tip: when an import is <b>Import Completed</b>, click its <b>Import ID</b> to find the result images in OMERO.
          </div>
        </div>
      </div>
      <div className="p-4">
        <HistoryFilters filters={filters} onChange={changeFilters} isAdmin={isAdmin}
          searchLabel="Search file names or import ID" />
        <HistoryList list={list} itemsKey="imports" columns={columns} storageKey="import-monitor" renderRow={renderRow}
          emptyText="No imports match these filters. Try a wider date range." onPage={changeFilters} />
      </div>
      <Drawer isOpen={Boolean(openUuid)} onClose={() => setOpenUuid(null)} title="Import details" size="min(560px, 90%)" style={{ top: 35 }}>
        {openUuid && <ImportDetail key={openUuid} uuid={openUuid} isAdmin={isAdmin} />}
      </Drawer>
    </div>
  );
}
