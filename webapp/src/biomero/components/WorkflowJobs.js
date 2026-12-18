// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useCallback, useMemo, useState } from "react";
import { Tag } from "@blueprintjs/core";
import { fetchWorkflowJobs } from "../../apiService";
import HistoryFilters, { defaultFilters, filtersToParams } from "../../shared/components/HistoryFilters";
import HistoryList from "../../shared/components/HistoryList";
import { durationLabel, startedLabel } from "../../shared/historyFormat";
import useHistoryList from "../../shared/useHistoryList";

const column = (key, label, width, minWidth = 80) => ({ key, label, width, minWidth });
const columnsFor = (showUsers, showGroup) => [column("job", "Slurm job", 100), column("state", "State", 130),
  column("progress", "Progress", 90), column("task", "Task", 200, 120),
  ...(showUsers ? [column("user", "User", 120)] : []), ...(showGroup ? [column("group", "Group", 120)] : []),
  column("started", "Started", 160, 110), column("duration", "Duration", 90)];

/** The Slurm jobs of the user's runs: state and progress next to the task and its version. */
export default function WorkflowJobs({ active, isAdmin }) {
  const [filters, setFilters] = useState(defaultFilters);
  const changeFilters = useCallback(patch => setFilters(previous => ({ ...previous, offset: 0, ...patch })), []);
  const params = useMemo(() => filtersToParams(filters), [filters]);
  const list = useHistoryList(fetchWorkflowJobs, params, active);
  // A member's jobs are always their own: user and group show only when the list can span several.
  const showUsers = filters.allUsers;
  const showGroup = filters.allGroups || filters.allUsers;
  const columns = useMemo(() => columnsFor(showUsers, showGroup), [showUsers, showGroup]);
  const renderRow = job => <tr key={job.slurm_job_id}>
    <td className="font-mono">{job.slurm_job_id}</td>
    <td>{job.state ? <Tag minimal>{job.state}</Tag> : "-"}</td>
    <td>{job.progress || "-"}</td>
    <td className="truncate" title={`${job.task_name} ${job.task_version || ""}`}>{job.task_name} {job.task_version}</td>
    {showUsers && <td className="truncate">{job.user_name}</td>}
    {showGroup && <td className="truncate">{job.group_name}</td>}
    <td>{startedLabel(job.started)}</td>
    <td>{durationLabel(job.started, job.ended) || "-"}</td>
  </tr>;
  return <>
    <HistoryFilters filters={filters} onChange={changeFilters} isAdmin={isAdmin} searchLabel="Search task name" />
    <HistoryList list={list} itemsKey="jobs" columns={columns} storageKey="slurm-jobs" renderRow={renderRow}
      emptyText="No Slurm jobs match these filters." onPage={changeFilters} />
  </>;
}
