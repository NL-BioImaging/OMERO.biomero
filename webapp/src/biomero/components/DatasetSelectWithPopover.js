import React, { useState } from "react";
import {
  Button,
  Callout,
  Popover,
  PopoverInteractionKind,
  Tooltip,
  TagInput,
  FormGroup,
} from "@blueprintjs/core";
import OmeroDataBrowser from "../../shared/components/OmeroDataBrowser";
import { useAppContext } from "../../AppContext";

// Label of the confirm button; instructions elsewhere refer to it by name.
export const CONFIRM_SELECTION_LABEL = "Use selection";

const DatasetSelectWithPopover = ({
  value,
  onChange,
  multiSelect = true,
  label = "",
  helperText = "",
  subLabel = "",
  tooltip = "",
  buttonText = "Add Dataset",
  placeholder = "Add new dataset name or select...",
  intent = "",
  allowedCategories = ["datasets", "plates", "screens"], // default: allow most except projects
  tagProps = undefined, // optional: (value, index) => TagProps for per-tag styling
  onClear = null, // optional: called when user clicks the clear-all X button
  selectionHint = "", // optional: short instruction shown above the tree
  selectContainerOfImage = false, // optional: clicking an image selects its dataset/plate
  confirmedItems = undefined, // optional: [{ index, data }] already confirmed; shown selected on reopen
}) => {
  const { state, updateState, toaster, loadOmeroTreeData, apiLoading } = useAppContext();
  const [isPopoverOpen, setPopoverOpen] = useState(false);

  // The shared tree selection is cleared on confirm so it does not leak into
  // other trees; reopening restores what this picker has confirmed.
  const handlePopoverInteraction = (nextOpen) => {
    if (nextOpen && !isPopoverOpen && confirmedItems) {
      updateState({
        omeroFileTreeSelection: confirmedItems.filter((item) => item?.index).map((item) => item.index),
      });
    }
    setPopoverOpen(nextOpen);
  };
  const getCategoryFromId = (id) => {
    if (!id) return undefined;
    if (id.startsWith("project-")) return "projects";
    if (id.startsWith("dataset-")) return "datasets";
    if (id.startsWith("screen-")) return "screens";
    if (id.startsWith("plate-")) return "plates";
    if (id.startsWith("image-")) return "images";
    if (id === "orphaned") return "orphaned"; // treat orphaned like images container? disallow by default
    return undefined;
  };

  const isDisallowed = (id, nodeData) => {
    const category = nodeData?.category || getCategoryFromId(id);
    // Always disallow projects
    if (category === "projects") return true;
    // Disallow if not in allowedCategories list
    if (category && !allowedCategories.includes(category)) return true;
    return false;
  };

  // Images are listed inside expanded datasets and plates. Find the allowed
  // container that lists this image so a click on it can select the container.
  // OMERO can link one image to several datasets: prefer one already selected.
  const findAllowedContainerOf = (imageId) => {
    const containers = Object.values(state.omeroFileTreeData || {}).filter(
      (node) =>
        node?.index &&
        !isDisallowed(node.index, node) &&
        (node.children || []).some(
          (child) => (typeof child === "string" ? child : child?.index) === imageId
        )
    );
    const selectedContainer = containers.find((node) =>
      state.omeroFileTreeSelection.includes(node.index)
    );
    return selectedContainer || containers[0];
  };

  const selectContainer = (container) => {
    const alreadySelected = state.omeroFileTreeSelection.includes(container.index);
    if (!alreadySelected) {
      updateState({
        omeroFileTreeSelection: multiSelect
          ? [...state.omeroFileTreeSelection, container.index]
          : [container.index],
      });
    }
    const containerType = (container.category || "").replace(/s$/, "") || "container";
    toaster?.show({
      intent: "primary",
      icon: "info-sign",
      message: `Selected ${containerType} "${container.data}". Confirm with ${CONFIRM_SELECTION_LABEL}, then choose single images in the image list.`,
    });
  };

  const handleInputChange = (nodeData) => {
    const nodeId = nodeData.id;
    // The tree passes its display node; category lives on the data node.
    const treeNode = state.omeroFileTreeData?.[nodeId];
    const category = treeNode?.category || getCategoryFromId(nodeId);

    if (category === "images" && selectContainerOfImage) {
      const container = findAllowedContainerOf(nodeId);
      if (container) {
        selectContainer(container);
        return;
      }
    }

    if (isDisallowed(nodeId, treeNode)) {
      toaster?.show({
        intent: "warning",
        icon: "warning-sign",
        message: disallowedSelectionMessage(category),
      });
      return;
    }
    toggleSelection(nodeId);
  };

  const toggleSelection = (nodeId) => {
    let updatedSelection;
    if (state.omeroFileTreeSelection.includes(nodeId)) {
      // Remove the node if it was already selected
      updatedSelection = state.omeroFileTreeSelection.filter(
        (id) => id !== nodeId
      );
    } else {
      // Add the node, with multi selection maybe
      if (!multiSelect) {
        updatedSelection = [nodeId];
      } else {
        updatedSelection = [...state.omeroFileTreeSelection, nodeId];
      }
    }
    updateState({ omeroFileTreeSelection: updatedSelection }); // update selector
  };

  // Suggested alternatives based on allowedCategories, e.g. "dataset or plate"
  const allowedItemsText = () => {
    const suggestions = [];
    if (allowedCategories.includes("datasets")) suggestions.push("dataset");
    if (allowedCategories.includes("plates")) suggestions.push("plate");
    if (allowedCategories.includes("screens")) suggestions.push("screen");

    if (suggestions.length === 0) return "an allowed item";
    if (suggestions.length === 1) return suggestions[0];
    if (suggestions.length === 2) return `${suggestions[0]} or ${suggestions[1]}`;
    return suggestions.slice(0, -1).join(", ") + `, or ${suggestions[suggestions.length - 1]}`;
  };

  const disallowedSelectionMessage = (category) => {
    if (category === "projects") {
      return `Projects cannot be selected. Select a ${allowedItemsText()}.`;
    }
    if (category === "datasets") {
      return `Datasets cannot be selected here. Select a ${allowedItemsText()}.`;
    }
    if (category === "screens") {
      return allowedCategories.includes("plates")
        ? "Screens cannot be selected directly. Expand and select a plate."
        : `Screens cannot be selected here. Select or create a ${allowedItemsText()}.`;
    }
    if (category === "plates") {
      return allowedCategories.includes("plates")
        ? "Plate selection currently disabled."
        : `Plates cannot be selected here. Select a ${allowedItemsText()}.`;
    }
    if (category === "images") {
      return `Single images cannot be selected here. Select the ${allowedItemsText()} that contains them.`;
    }
    if (category === "orphaned") {
      return `Orphaned images container cannot be selected. Choose a ${allowedItemsText()}.`;
    }
    return "This item cannot be selected here.";
  };

  const handleManualInputChange = (updatedValues) => {
    onChange(updatedValues, "manual"); // Pass the full array to the parent
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault(); // Prevent the default behavior (dialog closing)
    }
  };

  const handleSelectFolder = () => {
    const { omeroFileTreeSelection } = state;
    const validSelection = omeroFileTreeSelection.filter(
      (id) => !isDisallowed(id, state.omeroFileTreeData?.[id])
    );
    const invalidSelection = omeroFileTreeSelection.filter(
      (id) => isDisallowed(id, state.omeroFileTreeData?.[id])
    );

    if (validSelection.length === 0) {
      const allowedHuman = allowedCategories
        .map((c) => c.replace(/s$/, ""))
        .join(" / ");
      toaster?.show({
        intent: "warning",
        icon: "warning-sign",
        message: `Select at least one ${allowedHuman}. Projects and disallowed containers are ignored.`,
      });
      return; // Keep popover open
    }

    if (invalidSelection.length > 0) {
      toaster?.show({
        intent: "warning",
        icon: "filter",
        message: `${invalidSelection.length} item(s) ignored (not allowed here).`,
        timeout: 3000,
      });
    }

    onChange(validSelection); // Pass only valid IDs to parent
    setPopoverOpen(false); // Close popover once selection is made
    updateState({ omeroFileTreeSelection: [] });
  };

  const containsInvalid = state.omeroFileTreeSelection.some((id) =>
    isDisallowed(id, state.omeroFileTreeData?.[id])
  );
  const hasValidItems = state.omeroFileTreeSelection.some(
    (id) => !isDisallowed(id, state.omeroFileTreeData?.[id])
  );
  // A confirmed container can be missing from the tree after a refresh.
  const selectedNames = state.omeroFileTreeSelection.map(
    (id) =>
      state.omeroFileTreeData?.[id]?.data ||
      (confirmedItems || []).find((item) => item?.index === id)?.data ||
      id
  );

  const [refreshKey, setRefreshKey] = useState(0);

  const handleRefresh = async () => {
    await loadOmeroTreeData();
    setRefreshKey((prev) => prev + 1);
  };

  return (
    <FormGroup
      label={label}
      labelFor="upload-ex-dataset-options"
      helperText={helperText}
      subLabel={subLabel}
      intent={intent}
    >
      <TagInput
        placeholder={placeholder}
        values={value || []}
        onChange={handleManualInputChange}
        onKeyDown={handleKeyDown}
        intent={intent}
        tagProps={tagProps}
        rightElement={
          <div style={{ display: "flex", alignItems: "center" }}>
            {onClear && value?.length > 0 && (
              <Tooltip content="Clear all">
                <Button
                  minimal
                  small
                  icon="cross"
                  intent="danger"
                  onClick={onClear}
                />
              </Tooltip>
            )}
          <Popover
            interactionKind={PopoverInteractionKind.CLICK}
            isOpen={isPopoverOpen}
            onInteraction={handlePopoverInteraction}
            content={
              <div className="flex flex-col h-[60vh]">
                {selectionHint && (
                  <Callout intent="primary" icon="info-sign" compact className="m-4 mb-0 max-w-md">
                    {selectionHint}
                  </Callout>
                )}
                <div className="flex-1 overflow-y-auto p-4">
                  <OmeroDataBrowser
                    key={refreshKey}
                    onSelectCallback={(folder) => handleInputChange(folder)}
                  />
                </div>
                <div className="p-4 border-t bg-bp-surface">
                  <div className="flex items-center justify-end gap-2">
                    <span className="bp5-text-muted text-sm truncate mr-auto max-w-xs" title={selectedNames.join(", ")}>
                      {selectedNames.length
                        ? `Selected: ${selectedNames.join(", ")}`
                        : "Nothing selected yet"}
                    </span>
                    <Tooltip content="Refresh file tree">
                      <Button
                        icon="refresh"
                        onClick={handleRefresh}
                        loading={apiLoading}
                      />
                    </Tooltip>
                    <Tooltip
                      content={
                        !hasValidItems
                          ? "No valid items selected."
                          : containsInvalid
                          ? "Some selections invalid and will be ignored."
                          : "Confirm selection"
                      }
                    >
                      <Button
                        icon="send-message"
                        text={CONFIRM_SELECTION_LABEL}
                        onClick={handleSelectFolder}
                        intent={containsInvalid ? "warning" : "primary"}
                        disabled={!hasValidItems}
                      />
                    </Tooltip>
                  </div>
                </div>
              </div>
            }
          >
            <Tooltip
              content={tooltip}
              placement="bottom"
              defaultIsOpen={true}
              usePortal={false}
            >
              <Button icon="folder-open" text={buttonText} />
            </Tooltip>
          </Popover>
          </div>
        }
      />
    </FormGroup>
  );
};

export default DatasetSelectWithPopover;
