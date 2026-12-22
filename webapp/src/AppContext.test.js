import React from "react";
import { render, screen, act } from "@testing-library/react";

import { AppProvider, useAppContext, WorkflowSubmitToast } from "./AppContext";
import { fetchScriptData, runWorkflow } from "./apiService";

jest.mock("./apiService", () => ({
  ...jest.requireActual("./apiService"),
  fetchScriptData: jest.fn(),
  runWorkflow: jest.fn(),
}));
const mockToastShow = jest.fn();
const mockToaster = { show: mockToastShow }; // stable, or the provider re-renders forever
jest.mock("@blueprintjs/core", () => {
  const React = require("react");
  return {
    ...jest.requireActual("@blueprintjs/core"),
    OverlayToaster: React.forwardRef((props, ref) => {
      React.useImperativeHandle(ref, () => mockToaster, []);
      return null;
    }),
  };
});
jest.mock("./constants", () => ({
  ...jest.requireActual("./constants"),
  getDjangoConstants: () => ({ user: { active_group_id: 1 }, urls: {}, ui: {} }),
}));


const props = {
  workflowName: "cisegmentation",
  params: { IDs: [1], Data_Type: "Image" },
  metadata: { inputs: [] },
};


test("warns inline workflows to keep the OMERO session active", () => {
  render(<WorkflowSubmitToast {...props} executionMode="inline" />);

  expect(screen.getByText(/Do not log out or close this browser tab/)).toBeInTheDocument();
  expect(screen.queryByText(/runs in the background/)).not.toBeInTheDocument();
});


test("allows the browser tab to close for detached workflows", () => {
  render(<WorkflowSubmitToast {...props} executionMode="detached" />);

  expect(screen.getByText(/runs in the background/)).toBeInTheDocument();
  expect(screen.getByText(/You may close this tab or browser window/)).toBeInTheDocument();
  expect(screen.queryByText(/You may .*log out/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Do not log out/)).not.toBeInTheDocument();
});

test("submission names the source only when parameters and version are unchanged", () => {
  const params = { IDs: [1], Data_Type: "Image", version: "v1", diameter: 12 };
  const metadata = { inputs: [{ id: "diameter" }] };
  const historyRun = { id: "old-uuid", values: { version: "v1", diameter: 12 } };
  const view = render(<WorkflowSubmitToast {...props} params={params} metadata={metadata} historyRun={historyRun} />);
  expect(screen.getByText("Parameters (2) — unchanged from old-uuid")).toBeInTheDocument();
  view.rerender(<WorkflowSubmitToast {...props} params={{ ...params, diameter: 13 }} metadata={metadata} historyRun={historyRun} />);
  expect(screen.queryByText(/unchanged from old-uuid/)).not.toBeInTheDocument();
});


const renderProvider = () => {
  const seen = {};
  const Probe = () => {
    seen.ctx = useAppContext();
    return null;
  };
  render(<AppProvider><Probe /></AppProvider>);
  return seen;
};

test("a script details request does not set the page-wide loading or error state", async () => {
  fetchScriptData.mockReturnValue(new Promise(() => {}));
  const seen = renderProvider();
  await act(async () => {
    seen.ctx.fetchScriptDetails(1, "Script");
  });
  // A Save (or anything else) is not held back or marked by the open request.
  expect(seen.ctx.apiLoading).toBe(false);
  expect(seen.ctx.apiError).toBeNull();
});

test("no script processor: fetchScriptDetails answers no_processor and stops asking until Retry", async () => {
  fetchScriptData.mockReset();
  fetchScriptData.mockResolvedValue({
    script_menu: [{ id: 1, name: "Script" }],
    processor_available: false,
  });
  const seen = renderProvider();
  let result;
  await act(async () => {
    result = await seen.ctx.fetchScriptDetails(1, "Script");
  });
  expect(result).toBe("no_processor");
  expect(seen.ctx.scriptProcessor.available).toBe(false);
  await act(async () => {
    result = await seen.ctx.fetchScriptDetails(2, "Other");
  });
  expect(result).toBe("no_processor");
  expect(fetchScriptData).toHaveBeenCalledTimes(1);
  act(() => seen.ctx.retryScriptProcessor());
  expect(seen.ctx.scriptProcessor).toEqual({ available: true, attempt: 1 });
  fetchScriptData.mockResolvedValue({
    script_menu: [{ id: 2, name: "Other" }],
    processor_available: true,
  });
  await act(async () => {
    result = await seen.ctx.fetchScriptDetails(2, "Other");
  });
  expect(result).toBe("ok");
});

test("a failed script details request resolves to error without touching the page state", async () => {
  fetchScriptData.mockReset();
  fetchScriptData.mockRejectedValue(new Error("Request failed with status code 400"));
  const spy = jest.spyOn(console, "error").mockImplementation(() => {});
  const seen = renderProvider();
  let result;
  await act(async () => {
    result = await seen.ctx.fetchScriptDetails(1, "Script");
  });
  spy.mockRestore();
  expect(result).toBe("error");
  expect(seen.ctx.apiError).toBeNull();
});

describe("a failed workflow start", () => {
  const start = async (error) => {
    runWorkflow.mockRejectedValue(error);
    mockToastShow.mockClear();
    const spy = jest.spyOn(console, "error").mockImplementation(() => {});
    const seen = renderProvider();
    await act(async () => {
      await seen.ctx.runWorkflowData("cellpose", { IDs: [1, 2], diameter: 12 });
    });
    spy.mockRestore();
    return mockToastShow.mock.calls[0][0].message;
  };

  test("the toast holds the server's sentence only, not the parameters or the client text", async () => {
    const message = await start(Object.assign(new Error("Request failed with status code 500"), {
      response: { data: { error: "The workflow could not be started. Contact your administrator if this repeats." } },
    }));
    expect(message).toBe(
      "cellpose: The workflow could not be started. Contact your administrator if this repeats.");
    expect(message).not.toMatch(/Params|diameter|status code/);
  });

  test("an error without a server sentence gets a fixed one", async () => {
    const message = await start(Object.assign(new Error("Request failed with status code 502"), {
      response: { data: "<html>proxy error</html>" },
    }));
    expect(message).toBe("cellpose: The workflow could not be started.");
  });
});
