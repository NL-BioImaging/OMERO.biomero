import { codePointNameCompare, mapWithLimit, transformStructure } from "./utils";

test("top-level OMERO sources use character-aware alphabetical order", () => {
  const tree = transformStructure({
    projects: [
      { id: 1, name: "~AnalysisSettings", childCount: 1 },
      { id: 2, name: "+AnalysisWorkspaces", childCount: 1 },
      { id: 3, name: "SolHunt", childCount: 1 },
    ],
  });

  expect(tree.root.children.slice(0, 3)).toEqual([
    "project-2",
    "project-3",
    "project-1",
  ]);
  expect(codePointNameCompare("+AnalysisWorkspaces", "~AnalysisSettings")).toBeLessThan(0);
});

test("a top-level plate without plate acquisitions can still be expanded", () => {
  const tree = transformStructure({ plates: [{ id: 5, name: "384-well", childCount: 0 }] });

  expect(tree["plate-5"].isFolder).toBe(true);
});

describe("mapWithLimit", () => {
  const deferred = () => {
    let resolve, reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
  };
  const tick = () => new Promise((r) => setTimeout(r, 0));

  test("keeps input order when tasks finish out of order", async () => {
    const d = [deferred(), deferred(), deferred()];
    const result = mapWithLimit([0, 1, 2], 3, (i) => d[i].promise);
    d[2].resolve("c"); d[0].resolve("a"); d[1].resolve("b");
    expect(await result).toEqual(["a", "b", "c"]);
  });

  test("never runs more than the limit and starts the next on completion", async () => {
    const d = Array.from({ length: 5 }, deferred);
    let running = 0, peak = 0;
    const started = [];
    const result = mapWithLimit([0, 1, 2, 3, 4], 2, async (i) => {
      started.push(i); running++; peak = Math.max(peak, running);
      try { return await d[i].promise; } finally { running--; }
    });
    await tick();
    expect(started).toEqual([0, 1]);
    d[1].resolve(1); await tick();
    expect(started).toEqual([0, 1, 2]);
    [0, 2, 3, 4].forEach((i) => d[i].resolve(i));
    expect(await result).toEqual([0, 1, 2, 3, 4]);
    expect(peak).toBe(2);
  });

  test("an empty list gives an empty result", async () => {
    expect(await mapWithLimit([], 3, jest.fn())).toEqual([]);
  });

  test("a failure rejects the call and starts no further task", async () => {
    const task = jest.fn((i) => (i === 0 ? Promise.reject(new Error("boom")) : new Promise(() => {})));
    await expect(mapWithLimit([0, 1, 2, 3, 4], 2, task)).rejects.toThrow("boom");
    await tick();
    expect(task).toHaveBeenCalledTimes(2);
  });
});
