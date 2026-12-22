import React, { useEffect, useState } from "react";
import { useAppContext } from "../../AppContext";
import { Card, Elevation, H6, Button } from "@blueprintjs/core";
import { launchScript } from "../scriptActions";
import { createLimiter } from "../../utils";

// At most two script detail requests at a time, for the whole page: each one
// runs a script on the server's script processor.
const detailLimiter = createLimiter(2);

const needsDetails = (script) =>
  !script.description ||
  script.description === "No description available" ||
  !script.authors ||
  script.authors === "Unknown" ||
  !script.version ||
  script.version === "Unknown";

// `active`: the card is on the selected tab and in the open section; only
// those cards ask for their details.
const ScriptCard = ({ script, active = true }) => {
  const {
    openScriptWindow,
    fetchScriptDetails,
    scriptProcessor,
    markSlurmInitExecuted,
    markSlurmCheckExecuted,
    needsSlurmInit,
    needsSlurmCheck
  } = useAppContext();
  // Loading and error belong to this card; one request failing elsewhere
  // never shows here.
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const processorAvailable = scriptProcessor?.available !== false;
  const attempt = scriptProcessor?.attempt || 0;
  const wanted = active && processorAvailable && needsDetails(script);

  useEffect(() => {
    if (!wanted) return undefined;
    let cancelled = false;
    setFailed(false);
    setLoading(true);
    detailLimiter(() =>
      cancelled ? "cancelled" : fetchScriptDetails(script.id, script.name)
    ).then((result) => {
      if (cancelled) return;
      setLoading(false);
      setFailed(result === "error");
    });
    return () => {
      cancelled = true;
    };
    // Details are requested once per card activation (and per Retry), not on
    // every change of the script object the answer itself updates.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, script.id, attempt]);

  const handleCardClick = () => {
    launchScript(script, { openScriptWindow, markSlurmInitExecuted, markSlurmCheckExecuted });
  };

  const isSlurmWorkflow = script.name === "Slurm Workflow";
  const isSlurmInit = script.name === "Slurm Init (Admin Only)";
  const isSlurmCheck = script.name === "Slurm Check Setup (Admin Only)";
  
  // Determine intent based on admin script importance
  const getScriptIntent = () => {
    if (isSlurmInit && needsSlurmInit()) {
      return "warning"; // Orange - Settings changed, init needed
    }
    if (isSlurmCheck && needsSlurmCheck()) {
      return "warning"; // Orange - Init was run, check recommended
    }
    if (isSlurmWorkflow) {
      return "success"; // Green - Main workflow
    }
    return "primary"; // Blue - Default
  };
  
  const isHighPriority = (isSlurmInit && needsSlurmInit()) || (isSlurmCheck && needsSlurmCheck());

  return (
    <Card
      key={script.id}
      className="script-card"
      interactive={true}
      onClick={handleCardClick}
      selected={isSlurmWorkflow || isHighPriority}
      elevation={Elevation.ONE}
    >
      <ScriptDetailsContent
        script={script}
        apiLoading={loading && wanted}
        handleCardClick={handleCardClick}
        intent={getScriptIntent()}
      />
      {failed && <p className="error">Could not load the details of this script.</p>}
    </Card>
  );
};

const ScriptDetailsContent = ({
  script,
  apiLoading,
  handleCardClick,
  intent,
}) => {
  return (
    <div>
      <H6 className={`script-name ${apiLoading ? "bp5-skeleton" : ""}`}>
        {apiLoading ? "Loading..." : script.name || "Lorem ipsum dolor"}
      </H6>
      <p className={`${apiLoading ? "bp5-skeleton" : ""}`}>
        {script?.description || "No description available"}
      </p>
      <p className={`${apiLoading ? "bp5-skeleton" : ""}`}>
        <strong>Authors:</strong> {script?.authors || "Unknown"}
      </p>
      <p className={`${apiLoading ? "bp5-skeleton" : ""}`}>
        <strong>Version:</strong> {script?.version || "Unknown"}
      </p>
      <Button
        intent={intent}
        icon="document"
        rightIcon="take-action"
        onClick={handleCardClick}
      >
        Run script
      </Button>
    </div>
  );
};

export default ScriptCard;
