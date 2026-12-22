// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { averageLabel } from "./WorkflowStats";

test("durations under a minute are shown in seconds", () => {
  expect(averageLabel(6.4)).toBe("6 s");
  expect(averageLabel(0)).toBe("0 s");
  expect(averageLabel(63.21)).toBe("1m 03s");
  expect(averageLabel(600)).toBe("10m 00s");
  expect(averageLabel(3900)).toBe("1h 05m");
  expect(averageLabel(null)).toBe("-");
});
