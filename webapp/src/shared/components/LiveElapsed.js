// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import { durationLabel } from "../historyFormat";
import { useNow } from "../usePolling";

/**
 * Elapsed time of one row. It owns the one-second ticker, so only this cell re-renders;
 * a finished item (with an `ended` time) does not tick at all.
 */
export default function LiveElapsed({ started, ended, active = true }) {
  const now = useNow(active && !ended);
  return durationLabel(started, ended || now) || "-";
}
