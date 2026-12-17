// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React from "react";
import { render, screen } from "@testing-library/react";
import SlurmQueueIndicator, { describeGresLoad, describeQueueLoad } from "./SlurmQueueIndicator";

const partition = overrides => ({
  partition: "normal", available: true, nodes_idle: 2, nodes_total: 3,
  cpus_idle: 14, cpus_total: 24, pending_jobs: 0, ...overrides,
});
const gres = overrides => ({ gres: "gpu:a100", free: 3, total: 8, requested: true, ...overrides });

test("shows free CPUs, and free GPU nodes without GPU counts", () => {
  render(<SlurmQueueIndicator queueLoad={{
    cpu: partition(),
    gpu: partition({ partition: "gpu", nodes_idle: 0, nodes_total: 1, pending_jobs: 14 }),
    gres: [],
  }} />);
  expect(screen.getByText("CPU 14/24 CPUs free")).toBeInTheDocument();
  expect(screen.getByText("GPU 0/1 nodes free · 14 waiting")).toBeInTheDocument();
});

test("shows free GPUs per requested type with the GPU partition's waiting jobs", () => {
  render(<SlurmQueueIndicator queueLoad={{
    cpu: partition(),
    gpu: partition({ partition: "gpu", pending_jobs: 12 }),
    gres: [gres(), gres({ gres: "gpu:t4", free: 2, total: 2, requested: false })],
  }} />);
  expect(screen.getByText("GPU 3/8 a100 free · 12 waiting")).toBeInTheDocument();
  expect(screen.queryByText(/t4/)).not.toBeInTheDocument();
  expect(screen.queryByText(/nodes free/)).not.toBeInTheDocument();
});

test("shows every GPU type when the configuration requests none in particular", () => {
  render(<SlurmQueueIndicator queueLoad={{
    cpu: partition(), gpu: null,
    gres: [gres({ requested: false }), gres({ gres: "gpu", free: 1, total: 4, requested: false })],
  }} />);
  expect(screen.getByText("GPU 3/8 a100 free")).toBeInTheDocument();
  expect(screen.getByText("GPU 1/4 free")).toBeInTheDocument();
});

test("shows only the CPU queue when there is no GPU partition or GPU", () => {
  render(<SlurmQueueIndicator queueLoad={{ cpu: partition(), gpu: null, gres: [] }} />);
  expect(screen.getByText("CPU 14/24 CPUs free")).toBeInTheDocument();
  expect(screen.queryByText(/^GPU/)).not.toBeInTheDocument();
});

test("renders nothing without a stored queue load", () => {
  const { container } = render(<SlurmQueueIndicator queueLoad={null} />);
  expect(container).toBeEmptyDOMElement();
});

describe("describeQueueLoad", () => {
  test("an idle partition is green and says what is free", () => {
    expect(describeQueueLoad("CPU", partition(), "cpus")).toEqual({
      text: "CPU 14/24 CPUs free",
      details: "Partition normal: 2 of 3 nodes and 14 of 24 CPUs idle; 0 jobs waiting for resources or priority. Partly used nodes count as busy.",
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

describe("describeGresLoad", () => {
  test("free GPUs without waiting jobs are green", () => {
    expect(describeGresLoad(gres(), partition({ partition: "gpu" }))).toEqual({
      text: "GPU 3/8 a100 free",
      details: "3 of 8 gpu:a100 free on nodes that accept jobs in partition gpu; 0 jobs waiting for resources or priority.",
      intent: "success",
    });
  });

  test("no free GPU makes it busy", () => {
    expect(describeGresLoad(gres({ free: 0 }), partition()).intent).toBe("warning");
  });

  test("a GPU partition that is not up is unavailable", () => {
    expect(describeGresLoad(gres(), partition({ available: false })).intent).toBe("danger");
  });
});
