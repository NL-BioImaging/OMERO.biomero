import React, { useEffect } from "react";
import { render, screen } from "@testing-library/react";
import { AppProvider, useAppContext } from "../AppContext";
import { fetchWorkflows, fetchWorkflowMetadata } from "../apiService";

jest.mock("../apiService", () => ({
  fetchWorkflows: jest.fn(),
  fetchWorkflowMetadata: jest.fn(),
}));
jest.mock("../constants", () => ({
  getDjangoConstants: () => ({ user: {}, urls: {}, ui: {} }),
}));

const ShowPolicies = () => {
  const { state, loadWorkflows } = useAppContext();
  useEffect(() => { loadWorkflows(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!state.workflows) return null;
  return state.workflows.map(({ name, computeOptions }) => (
    <p key={name}>{`${name}: ${JSON.stringify(computeOptions ?? null)}`}</p>
  ));
};

test("each workflow carries the CPU/GPU policy the server sent for it", async () => {
  fetchWorkflows.mockResolvedValue({
    workflows: ["cellpose", "measure"],
    computeOptions: { cellpose: { gpuDefault: true, gpuPerRun: true } },
  });
  fetchWorkflowMetadata.mockResolvedValue({ inputs: [] });

  render(<AppProvider><ShowPolicies /></AppProvider>);

  expect(await screen.findByText('cellpose: {"gpuDefault":true,"gpuPerRun":true}')).toBeInTheDocument();
  expect(screen.getByText("measure: null")).toBeInTheDocument();
});
