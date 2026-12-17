import React from "react";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import WorkflowInput from "./WorkflowInput";
import { useAppContext } from "../../AppContext";

jest.mock("../../AppContext", () => ({ useAppContext: jest.fn() }));
jest.mock("../../apiService", () => ({ fetchPlateImages: jest.fn() }));
jest.mock("./DatasetSelectWithPopover", () => ({ label }) => <div>{label}</div>);

const renderInput = (stateChanges) => {
  useAppContext.mockReturnValue({
    updateState: jest.fn(), loadThumbnails: jest.fn(), loadImagesForDataset: jest.fn(), apiLoading: false,
    state: { images: [], historicalInputImages: [], inputDatasets: [], omeroFileTreeData: {}, thumbnails: {},
      workflowInputState: { activeTab: "list" }, formData: { workflowMode: "images" },
      selectedWorkflow: { name: "cellpose" }, config: {}, user: { active_group_id: 0 }, ...stateChanges },
  });
  render(<WorkflowInput />);
};

test("explains where images appear before any dataset or plate is selected", () => {
  renderInput();

  expect(screen.getByText("No images selected yet")).toBeInTheDocument();
  expect(screen.queryByRole("tab", { name: /Image List/ })).not.toBeInTheDocument();
});

test("says a selected dataset is empty instead of blaming the search filter", () => {
  const dataset = { index: "dataset-54", id: 54, data: "Empty dataset", childCount: 0 };
  renderInput({ inputDatasets: [dataset], omeroFileTreeData: { "dataset-54": { ...dataset, children: [] } } });

  expect(screen.queryByText("No images selected yet")).not.toBeInTheDocument();
  // Both the list and the grid panel render the message.
  expect(screen.getAllByText("The selected datasets or plates contain no images.")).toHaveLength(2);
  expect(screen.queryByText("No images match your search.")).not.toBeInTheDocument();
});
