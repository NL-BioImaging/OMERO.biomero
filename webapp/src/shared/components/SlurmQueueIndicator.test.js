// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { act, render, screen } from "@testing-library/react";
import SlurmQueueIndicator, { describeQueueLoad } from "./SlurmQueueIndicator";
import { fetchSlurmQueueLoad } from "../../apiService";

jest.mock("../../apiService", () => ({ fetchSlurmQueueLoad: jest.fn() }));

const partition = overrides => ({
  partition: "normal", available: true, nodes_idle: 2, nodes_total: 3,
  cpus_idle: 14, cpus_total: 24, pending_jobs: 0, ...overrides,
});
const renderWith = async response => {
  fetchSlurmQueueLoad.mockResolvedValue(response);
  const view = render(<SlurmQueueIndicator />);
  await act(async () => { await Promise.resolve(); });
  return view;
};

beforeEach(() => { fetchSlurmQueueLoad.mockReset(); });

test("shows free CPUs, free GPU nodes and waiting jobs", async () => {
  await renderWith({
    enabled: true, available: true, checked_at: "2026-12-15T10:00:00",
    cpu: partition(),
    gpu: partition({ partition: "gpu", nodes_idle: 0, nodes_total: 1, pending_jobs: 14 }),
  });
  expect(screen.getByText("CPU 14/24 CPUs free")).toBeInTheDocument();
  expect(screen.getByText("GPU 0/1 nodes free · 14 waiting")).toBeInTheDocument();
});

test("shows only the CPU queue when no GPU partition is configured", async () => {
  await renderWith({ enabled: true, available: true, cpu: partition(), gpu: null });
  expect(screen.getByText("CPU 14/24 CPUs free")).toBeInTheDocument();
  expect(screen.queryByText(/^GPU/)).not.toBeInTheDocument();
});

test("renders nothing when the administrator has not enabled it", async () => {
  const { container } = await renderWith({ enabled: false });
  expect(container).toBeEmptyDOMElement();
});

test("renders nothing while another request reads the queue", async () => {
  const { container } = await renderWith({
    enabled: true, available: false, checking: true, reason: "Checking the Slurm queue.",
  });
  expect(container).toBeEmptyDOMElement();
});

test("says the load is unknown when the queue cannot be read", async () => {
  await renderWith({ enabled: true, available: false, reason: "The Slurm queue load script is not installed." });
  expect(screen.getByText("Queue load unknown")).toBeInTheDocument();
});

describe("describeQueueLoad", () => {
  test("an idle partition is green and says what is free", () => {
    expect(describeQueueLoad("CPU", partition(), "cpus")).toEqual({
      text: "CPU 14/24 CPUs free",
      details: "Partition normal: 2 of 3 nodes and 14 of 24 CPUs idle; 0 jobs of all users waiting. Partly used nodes count as busy.",
      intent: "success",
    });
  });

  test("waiting jobs make a partition busy even with free capacity", () => {
    expect(describeQueueLoad("CPU", partition({ pending_jobs: 1 }), "cpus").intent).toBe("warning");
  });

  test("no free unit makes a partition busy", () => {
    expect(describeQueueLoad("GPU", partition({ nodes_idle: 0 }), "nodes").intent).toBe("warning");
  });

  test("a partition that is not up is unavailable", () => {
    const summary = describeQueueLoad("GPU", partition({ available: false }), "nodes");
    expect(summary.text).toBe("GPU unavailable");
    expect(summary.intent).toBe("danger");
  });
});
