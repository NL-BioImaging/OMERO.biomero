// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useEffect, useMemo, useState } from "react";
import { Button, Classes, Menu, MenuItem, Popover, Switch } from "@blueprintjs/core";
import { DateRangePicker } from "@blueprintjs/datetime";
import "@blueprintjs/datetime/lib/css/blueprint-datetime.css";
import "./DateFilterControl.css";
import {
  DATE_PRESETS,
  createDateFilter,
  createDateFilterFromRange,
  getDateFilterLabel,
} from "../dateFilters";

// "Custom dates" is picked on the calendar, not from the list.
const PRESET_CHOICES = DATE_PRESETS.filter(({ value }) => value !== "custom");

const getPickerRange = ({ dateFrom, dateTo }) => {
  if (!dateFrom || !dateTo) return [null, null];

  const start = new Date(dateFrom);
  const end = new Date(dateTo);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return [null, null];
  }

  end.setDate(end.getDate() - 1);
  return [start, end];
};

const DateFilterControl = ({ value, onChange }) => {
  const { dateFrom, dateMode, dateTo, preset } = value;
  // The calendar shows only a custom range. Feeding it a preset's range makes it jump back to the
  // month the preset starts in whenever a day is picked.
  const [selectedRange, setSelectedRange] = useState(() =>
    getPickerRange(preset === "custom" ? value : {})
  );
  const today = useMemo(() => {
    const date = new Date();
    date.setHours(0, 0, 0, 0);
    return date;
  }, []);

  useEffect(() => {
    setSelectedRange(getPickerRange(preset === "custom" ? { dateFrom, dateTo } : {}));
  }, [dateFrom, dateTo, preset]);

  const hasCompleteRange = Boolean(selectedRange[0] && selectedRange[1]);

  const selectRange = (nextRange) => {
    setSelectedRange(nextRange);

    if (nextRange[0] && nextRange[1]) {
      onChange(createDateFilterFromRange(nextRange, dateMode));
    } else if (!nextRange[0] && !nextRange[1]) {
      onChange(createDateFilter("all"));
    }
  };

  const toggleMode = (event) => {
    const nextMode = event.target.checked ? "exclude" : "include";
    if (preset !== "custom") {
      onChange(createDateFilter(preset, nextMode));
    } else if (hasCompleteRange) {
      onChange(createDateFilterFromRange(selectedRange, nextMode));
    }
  };

  const clearRange = () => {
    const emptyRange = [null, null];
    setSelectedRange(emptyRange);
    onChange(createDateFilter("all"));
  };

  const content = (
    <div className={`${Classes.UI_TEXT} flex`}>
      <Menu aria-label="Date presets" className="min-w-[9rem]">
        {PRESET_CHOICES.map(({ value: presetValue, label }) => (
          <MenuItem
            key={presetValue}
            active={preset === presetValue}
            text={label}
            onClick={() => onChange(createDateFilter(presetValue, dateMode))}
          />
        ))}
      </Menu>
      <div>
      <DateRangePicker
        allowSingleDayRange
        className="date-filter-picker"
        highlightCurrentDay
        maxDate={today}
        shortcuts={false}
        singleMonthOnly
        value={selectedRange}
        onChange={selectRange}
      />
      <div className="flex items-center justify-between gap-4 p-3 pt-0">
        <Switch
          className="mb-0"
          checked={dateMode === "exclude"}
          disabled={preset === "all" || (preset === "custom" && !hasCompleteRange)}
          label="Exclude selected range"
          onChange={toggleMode}
        />
        <Button
          disabled={preset === "all" && !selectedRange[0] && !selectedRange[1]}
          icon="filter-remove"
          minimal
          text="Clear"
          onClick={clearRange}
        />
      </div>
      </div>
    </div>
  );

  return (
    <Popover content={content} placement="bottom-end">
      <Button
        icon="calendar"
        rightIcon="caret-down"
        text={getDateFilterLabel(value)}
      />
    </Popover>
  );
};

export default DateFilterControl;
