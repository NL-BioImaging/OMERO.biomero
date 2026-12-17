import React, { useState, useEffect, useRef } from "react";
import { ProgressBar, Icon, Tooltip, Intent, Button } from "@blueprintjs/core";
import { fetchSlurmStatus, requestSlurmStatusRefresh } from "../../apiService";
import { useAppContext } from "../../AppContext";
import SlurmQueueIndicator from "./SlurmQueueIndicator";

// After "check now", the worker checks within seconds; read the status until
// it has a new check time, for at most STATUS_REFRESH_MAX_POLLS reads.
export const STATUS_REFRESH_POLL_MS = 2000;
export const STATUS_REFRESH_MAX_POLLS = 10;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The server sends an ISO timestamp; show it as local time, or as sent if the
// browser cannot parse it.
const formatCheckedAt = (checkedAt) => {
  const date = new Date(checkedAt);
  return Number.isNaN(date.getTime()) ? String(checkedAt) : date.toLocaleTimeString();
};

const SlurmStatusIndicator = ({ onTabChange, onWorkflowError }) => {
  const { updateState } = useAppContext();
  const lastCheckedRef = useRef(null);
  const mountedRef = useRef(true);
  const [refreshing, setRefreshing] = useState(false);
  // Store the tab value present on mount so the tab-change effect can ignore it
  const initialTabRef = useRef(null);
  const [status, setStatus] = useState({
    status: "checking",
    message: "Checking SLURM status...",
    icon: "time",
    intent: Intent.NONE,
    isLoading: true
  });

  const checkStatus = async () => {
    setStatus(prev => ({ ...prev, isLoading: true }));
    
    try {
      const result = await fetchSlurmStatus();
      
      // Map backend response to proper BlueprintJS intents
      let intent = Intent.NONE;
      if (result.intent === "success") intent = Intent.SUCCESS;
      else if (result.intent === "danger") intent = Intent.DANGER;
      else if (result.intent === "warning") intent = Intent.WARNING;
      
      lastCheckedRef.current = result.last_checked;
      setStatus({
        status: result.status,
        message: result.stored
          ? `${result.message} Checked at ${formatCheckedAt(result.last_checked)}.`
          : result.message,
        icon: result.icon,
        intent: intent,
        last_checked: result.last_checked,
        queueLoad: result.queue_load || null,
        isLoading: false
      });
      
      // Store workflow version data in app state for use by RunPanel
      if (result.workflow_versions) {
        updateState({ 
          workflowVersions: result.workflow_versions,
          slurmStatus: result.status,
          capabilities: result.capabilities || {},
        });
      } else {
        updateState({
          slurmStatus: result.status,
          capabilities: result.capabilities || {},
        });
      }
      return result;
    } catch (error) {
      setStatus({
        status: "error",
        message: "Failed to check SLURM status",
        icon: "error",
        intent: Intent.DANGER,
        isLoading: false
      });
      // Clear version data on error
      updateState({ 
        workflowVersions: {},
        slurmStatus: "error",
        capabilities: {},
      });
    }
  };

  // Check on mount and when Run tab is accessed
  useEffect(() => {
    initialTabRef.current = onTabChange; // record tab value at mount
    checkStatus();
    return () => { mountedRef.current = false; };
  }, []);

  // React to tab changes — skip if this is the same value that was present on mount
  useEffect(() => {
    if (onTabChange === initialTabRef.current) return; // same as mount value, already handled
    if (onTabChange === 'Run') checkStatus();
  }, [onTabChange]);

  // React to workflow submission errors
  useEffect(() => {
    if (onWorkflowError) {
      // Delay slightly to allow error to be processed
      setTimeout(() => checkStatus(), 500);
    }
  }, [onWorkflowError]);

  const getProgressValue = () => {
    if (status.isLoading) return undefined; // Indeterminate spinner
    if (status.status === "online") return 1.0;
    if (status.status === "offline" || status.status === "error") return 0.0;
    return 0.5; // unknown/checking
  };

  const getIntent = () => {
    if (status.status === "online") return Intent.SUCCESS;
    if (status.status === "offline" || status.status === "error") return Intent.DANGER;
    return Intent.WARNING;
  };

  // Ask the worker to check now, then read the status until the new check is
  // stored. Without stored checks (or when the request is ignored because the
  // last check is seconds old), one read of the status is all there is.
  const handleManualRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      const before = lastCheckedRef.current;
      let requested = false;
      try {
        requested = Boolean((await requestSlurmStatusRefresh())?.requested);
      } catch (error) {
        requested = false;
      }
      let result = await checkStatus();
      for (let poll = 1; requested && mountedRef.current && result?.last_checked === before
        && poll < STATUS_REFRESH_MAX_POLLS; poll += 1) {
        await sleep(STATUS_REFRESH_POLL_MS);
        if (mountedRef.current) result = await checkStatus();
      }
    } finally {
      if (mountedRef.current) setRefreshing(false);
    }
  };

  return (
    <div className="flex items-center space-x-2 ml-6 px-3 py-1 border rounded-md bg-bp-surface">
      <Tooltip content="Check the SLURM cluster now" position="bottom">
        <Button
          icon="refresh"
          minimal={true}
          small={true}
          loading={status.isLoading || refreshing}
          onClick={handleManualRefresh}
          intent={getIntent()}
        />
      </Tooltip>
      
      <Tooltip content={status.message} position="bottom">
        <div className="flex items-center space-x-2">
          <Icon 
            icon={status.isLoading ? "time" : status.icon} 
            intent={getIntent()}
            size={14}
          />
          
          <div className="flex items-center space-x-2">
            <span className="text-sm font-medium">SLURM:</span>
            <span className="text-sm capitalize font-medium">
              {status.status}
            </span>
          </div>
          
          <div className="w-16">
            <ProgressBar
              value={getProgressValue()}
              intent={getIntent()}
              stripes={status.status === "offline" || status.status === "error"}
              animate={true}
            />
          </div>
        </div>
      </Tooltip>

      <SlurmQueueIndicator queueLoad={status.status === "online" ? status.queueLoad : null} />
    </div>
  );
};

export default SlurmStatusIndicator;
