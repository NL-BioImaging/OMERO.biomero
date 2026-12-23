import React, { useEffect } from "react";
import { render, screen, waitFor, act } from "@testing-library/react";
import { AppProvider, useAppContext } from "../AppContext";
import { fetchWorkflows, fetchWorkflowMetadata } from "../apiService";

jest.mock("../apiService", () => ({
  fetchWorkflows: jest.fn(),
  fetchWorkflowMetadata: jest.fn(),
}));
jest.mock("../constants", () => ({
  getDjangoConstants: () => ({ user: {}, urls: {}, ui: {} }),
}));

const Probe = () => {
  const { state, apiError: error, loading, loadWorkflows } = useAppContext();
  useEffect(() => { loadWorkflows(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      {error && <p>{`error: ${error}`}</p>}
      {state.workflowsError && <p>{`list error: ${state.workflowsError}`}</p>}
      <p>{loading ? "busy" : "idle"}</p>
      {(state.workflows || []).map(({ name, githubUrl, metadata, metadataError }) => (
        <p key={name}>{metadataError
          ? `${name}|failed|${metadataError}`
          : `${name}|${githubUrl}|${metadata.description}`}</p>
      ))}
    </>
  );
};

const names = Array.from({ length: 18 }, (_, i) => `wf${i}`);
const tick = () => act(() => new Promise((r) => setTimeout(r, 0)));

beforeEach(() => {
  jest.resetAllMocks();
  fetchWorkflows.mockResolvedValue({ workflows: names });
});

test("at most 3 workflow descriptors are requested at once, all 18 end up in order", async () => {
  const pending = {};
  let open = 0, peak = 0;
  fetchWorkflowMetadata.mockImplementation((name) => {
    open++; peak = Math.max(peak, open);
    return new Promise((resolve) => {
      pending[name] = () => {
        open--;
        resolve({ description: `d-${name}`, githubUrl: `https://gh/${name}` });
      };
    });
  });

  render(<AppProvider><Probe /></AppProvider>);
  await waitFor(() => expect(fetchWorkflowMetadata).toHaveBeenCalledTimes(3));
  expect(open).toBe(3);

  await act(async () => { pending.wf1(); });
  await waitFor(() => expect(fetchWorkflowMetadata).toHaveBeenCalledTimes(4));
  expect(open).toBe(3);

  for (let i = 0; i < 18; i++) {
    await waitFor(() => expect(pending[`wf${i}`]).toBeDefined());
    if (i !== 1) await act(async () => { pending[`wf${i}`](); });
  }
  expect(await screen.findByText("wf17|https://gh/wf17|d-wf17")).toBeInTheDocument();
  expect(peak).toBe(3);
  const rows = screen.getAllByText(/^wf\d+\|/).map((p) => p.textContent);
  expect(rows).toEqual(names.map((n) => `${n}|https://gh/${n}|d-${n}`));
});

test("one failing descriptor stays in the list with the server's sentence, the others load", async () => {
  fetchWorkflowMetadata.mockImplementation((name) =>
    name === "wf2"
      ? Promise.reject({ response: { data: { error: "Repository not found" } } })
      : Promise.resolve({ description: "x", githubUrl: `https://gh/${name}` })
  );
  render(<AppProvider><Probe /></AppProvider>);
  expect(await screen.findByText("wf17|https://gh/wf17|x")).toBeInTheDocument();
  const rows = screen.getAllByText(/^wf\d+\|/).map((p) => p.textContent);
  expect(rows).toEqual(names.map((n) => n === "wf2"
    ? "wf2|failed|Repository not found" : `${n}|https://gh/${n}|x`));
  expect(screen.queryByText(/^error:/)).toBeNull();
});

test("a rejection without a response body gives the fixed sentence", async () => {
  fetchWorkflowMetadata.mockImplementation((name) =>
    name === "wf0" ? Promise.reject(new Error("Network Error")) : Promise.resolve({ description: "x" })
  );
  render(<AppProvider><Probe /></AppProvider>);
  expect(await screen.findByText("wf0|failed|The workflow description could not be loaded.")).toBeInTheDocument();
});

test("a failed list request sets the error and ends loading", async () => {
  fetchWorkflows.mockRejectedValue({ message: "Bad Gateway", response: { data: { error: "OMERO is down" } } });
  render(<AppProvider><Probe /></AppProvider>);
  expect(await screen.findByText("list error: OMERO is down")).toBeInTheDocument();
  expect(screen.getByText("error: Bad Gateway")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByText("idle")).toBeInTheDocument());
  expect(fetchWorkflowMetadata).not.toHaveBeenCalled();
});
