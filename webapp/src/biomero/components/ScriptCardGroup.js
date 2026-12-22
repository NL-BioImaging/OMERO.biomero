import React from "react";
import { CardList, Section, SectionCard } from "@blueprintjs/core";
import ScriptCard from "./ScriptCard";
import "@blueprintjs/core/lib/css/blueprint.css";

// `tabActive`: the tab of this group is the selected one.
const ScriptCardGroup = ({ folder, folderId, isOpen, tabActive = true, onToggle }) => {
  const handleToggle = () => {
    onToggle(folderId);
  };

  const collapseProps = {
    isOpen: isOpen,
    onToggle: handleToggle,
    keepChildrenMounted: true,
  };

  return (
    <Section
      title={folder.name
        .replace(/_/g, " ")
        .replace(/\b\w/g, (c) => c.toUpperCase())}
      collapsible={true}
      collapseProps={collapseProps}
      className="bg-bp-surface"
    >
      <SectionCard
        padded={false}
        className="docs-section-card docs-section-card-limited-height"
      >
        <CardList bordered={false}>
          {folder.ul.map((script) => (
            <ScriptCard
              key={script.id}
              script={script}
              active={tabActive && isOpen}
            />
          ))}
        </CardList>
      </SectionCard>
    </Section>
  );
};

export default ScriptCardGroup;
