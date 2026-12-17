// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { useEffect } from "react";
import { Button, Card, Elevation, H3, H4, Icon } from "@blueprintjs/core";
import { useAppContext } from "./AppContext";
import { configFlagEnabled } from "./utils";

const TaskCard = ({ app, uploaderEnabled, onChoose }) => (
  // The whole card is clickable; the button inside gives keyboard users the
  // same action because its click bubbles to the card.
  <Card
    interactive
    elevation={Elevation.ONE}
    onClick={onChoose}
    className="flex flex-col gap-3 w-72"
  >
    <Icon icon={app.icon} size={32} intent="primary" />
    <H4 className="m-0">{app.label}</H4>
    <p className="bp5-text-muted flex-1">
      {uploaderEnabled && app.uploadDescription ? app.uploadDescription : app.description}
    </p>
    <Button intent="primary" icon={app.icon} text={`Open ${app.label}`} />
  </Card>
);

const TaskChoice = ({ apps, onChoose }) => {
  // The uploader setting lives in biomero-config.json, not in WEBCLIENT.UI.
  const { state, loadBiomeroConfig } = useAppContext();
  const uploaderEnabled = configFlagEnabled(state.config?.UPLOADER?.enabled);
  const needsUploaderSetting = apps.some((app) => app.uploadDescription);

  useEffect(() => {
    if (needsUploaderSetting) loadBiomeroConfig();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsUploaderSetting]);

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <H3>What would you like to do?</H3>
      <div className="flex flex-wrap gap-6 mt-4">
        {apps.map((app) => (
          <TaskCard
            key={app.name}
            app={app}
            uploaderEnabled={uploaderEnabled}
            onChoose={() => onChoose(app.name)}
          />
        ))}
      </div>
    </div>
  );
};

export default TaskChoice;
