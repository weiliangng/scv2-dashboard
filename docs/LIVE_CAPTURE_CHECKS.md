# Live capture and rendering checks

The desktop dashboard is independent of the SCV2 source repository and has no
controller simulator, native C library, or Test Lab page. Recordings are managed
from the recording bar below the live pages.

## Automated checks

- Source self-test checks the telemetry parsers, timestamps, graph buffering,
  HUD rules and USB CLI transaction without hardware.
- The unit suite verifies serial/TCP capture, recorder errors and overflow,
  full-session snapshots, CSV export, board calibration, CAN presentation,
  standalone imports and the six live dashboard pages.
- `scripts/review-board-hud.py` renders real HUD controls offscreen, checks stale
  telemetry and confirms hidden/cached rendering behavior.
- The Windows package build runs the executable self-test. Release source ZIPs
  contain this repository alone with pinned Python dependencies.

## Physical capture check

Connect a telemetry source; confirm that the recording bar shows a session path
and increasing chunk count. Export telemetry while recording and verify that
`telemetry.csv`, `measurements.csv`, `export_info.json` and `raw_session/` exist.
Pause live plots: capture and numeric status must continue. Disconnect and inspect
recorder metadata for completion, errors and drops. Records lost before the PC
are not recoverable by the recorder. T4, D2 and L1 parsing does not establish the
accuracy of the board's physical measurements or local identifier.
