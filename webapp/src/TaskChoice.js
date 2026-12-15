import { Button, Card, Elevation, H3, H4, Icon } from "@blueprintjs/core";

// One entry per BIOMERO app, shared by the navbar and the task choice cards.
export const APP_TASKS = {
  import: {
    label: "Import",
    icon: "cloud-upload",
    description:
      "Bring new images from your group's data folders into OMERO.",
  },
  biomero: {
    label: "Analyze",
    icon: "data-sync",
    description:
      "Run workflows on images that are already in OMERO. You choose " +
      "them from OMERO, not from the data folders.",
  },
  "data-analysis": {
    label: "Data Analysis",
    icon: "applications",
    description: "Explore OMERO data and results in an analysis workspace.",
  },
};

const TaskCard = ({ task, onChoose }) => (
  // The whole card is clickable; the button inside gives keyboard users the
  // same action because its click bubbles to the card.
  <Card
    interactive
    elevation={Elevation.ONE}
    onClick={onChoose}
    className="flex flex-col gap-3 w-72"
  >
    <Icon icon={task.icon} size={32} intent="primary" />
    <H4 className="m-0">{task.label}</H4>
    <p className="bp5-text-muted flex-1">{task.description}</p>
    <Button intent="primary" icon={task.icon} text={`Open ${task.label}`} />
  </Card>
);

const TaskChoice = ({ appNames, onChoose }) => (
  <div className="p-6 max-w-5xl mx-auto">
    <H3>What would you like to do?</H3>
    <div className="flex flex-wrap gap-6 mt-4">
      {appNames.map((name) => (
        <TaskCard
          key={name}
          task={APP_TASKS[name]}
          onChoose={() => onChoose(name)}
        />
      ))}
    </div>
  </div>
);

export default TaskChoice;
