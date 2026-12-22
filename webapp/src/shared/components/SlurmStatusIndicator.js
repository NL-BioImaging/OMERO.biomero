import React, { useState, useEffect, useRef } from "react";
import { ProgressBar, Spinner, Icon, Tooltip, Intent, Button } from "@blueprintjs/core";
import { fetchSlurmStatus } from "../../apiService";
import { useAppContext } from "../../AppContext";

// The server answers "checking" until the stored cluster check exists; ask
// again every 2 s, but not while the tab is hidden and not for ever (the server
// turns a check that never answers into "unknown" well before this).
const POLL_INTERVAL_MS = 2000;
const POLL_LIMIT_MS = 90000;

const SlurmStatusIndicator = ({ onTabChange, onWorkflowError }) => {
  const { updateState } = useAppContext();
  // Store the tab value present on mount so the tab-change effect can ignore it
  const initialTabRef = useRef(null);
  const [status, setStatus] = useState({
    status: "checking",
    message: "Checking SLURM status...",
    icon: "time",
    intent: Intent.NONE,
    isLoading: true
  });

  const mountedRef = useRef(true);
  const requestRef = useRef(0);
  const pollTimerRef = useRef(null);
  const pollStartRef = useRef(null);
  const pollLimitRef = useRef(POLL_LIMIT_MS);

  const stopPolling = () => {
    clearTimeout(pollTimerRef.current);
    pollTimerRef.current = null;
  };

  const schedulePoll = () => {
    if (pollStartRef.current === null) pollStartRef.current = Date.now();
    if (Date.now() - pollStartRef.current > pollLimitRef.current) {
      pollStartRef.current = null;
      setStatus({
        status: "unknown",
        message: "The SLURM cluster check did not answer",
        icon: "warning-sign",
        intent: Intent.WARNING,
        isLoading: false
      });
      updateState({ slurmStatus: "unknown" });
      return;
    }
    stopPolling();
    pollTimerRef.current = setTimeout(() => {
      pollTimerRef.current = null;
      // A hidden tab waits: the visibility handler polls again when shown
      if (document.hidden) return;
      checkStatus(false, true);
    }, POLL_INTERVAL_MS);
  };

  const checkStatus = async (refresh = false, polling = false) => {
    stopPolling();
    if (!polling) pollStartRef.current = null;
    const request = ++requestRef.current;
    setStatus(prev => ({ ...prev, isLoading: !polling }));

    try {
      const result = await fetchSlurmStatus(refresh);
      // A newer request, or an unmounted page, owns the state now
      if (!mountedRef.current || request !== requestRef.current) return;

      // Map backend response to proper BlueprintJS intents
      let intent = Intent.NONE;
      if (result.intent === "success") intent = Intent.SUCCESS;
      else if (result.intent === "danger") intent = Intent.DANGER;
      else if (result.intent === "warning") intent = Intent.WARNING;

      if (result.status === "checking") {
        // No stored answer yet: leave slurmStatus unset so the cards keep
        // their Checking state, and ask again shortly.
        setStatus({
          status: "checking",
          message: result.message,
          icon: "time",
          intent: Intent.NONE,
          isLoading: true
        });
        // A long configured check timeout widens the wait
        pollLimitRef.current = Math.max(
          POLL_LIMIT_MS, ((result.check_window || 0) + 30) * 1000);
        updateState({ slurmStatus: undefined, capabilities: result.capabilities || {} });
        schedulePoll();
        return;
      }
      pollStartRef.current = null;

      setStatus({
        status: result.status,
        message: result.message,
        icon: result.icon,
        intent: intent,
        last_checked: result.last_checked,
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
    } catch (error) {
      if (!mountedRef.current || request !== requestRef.current) return;
      pollStartRef.current = null;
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

  useEffect(() => {
    mountedRef.current = true;
    const resumeWhenVisible = () => {
      if (!document.hidden && pollStartRef.current !== null && pollTimerRef.current === null) {
        pollStartRef.current = Date.now(); // time in a hidden tab does not count
        checkStatus(false, true);
      }
    };
    document.addEventListener("visibilitychange", resumeWhenVisible);
    return () => {
      mountedRef.current = false;
      document.removeEventListener("visibilitychange", resumeWhenVisible);
      stopPolling();
    };
  }, []);

  // Check on mount and when Run tab is accessed
  useEffect(() => {
    initialTabRef.current = onTabChange; // record tab value at mount
    checkStatus();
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
      setTimeout(() => checkStatus(true), 500);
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

  const handleManualRefresh = () => {
    checkStatus(true);
  };

  return (
    <div className="flex items-center space-x-2 ml-6 px-3 py-1 border rounded-md bg-bp-surface">
      <Tooltip content="Refresh SLURM status" position="bottom">
        <Button
          icon="refresh"
          minimal={true}
          small={true}
          loading={status.isLoading}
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
    </div>
  );
};

export default SlurmStatusIndicator;
