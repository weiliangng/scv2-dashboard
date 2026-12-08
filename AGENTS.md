# Development guidance

- Keep the `T1` field order in `src/scv2_dashboard.py` synchronized with
  `docs/PROTOCOL.md` and the SCV2 firmware.
- Treat changes to the number, order, units, or meaning of telemetry fields as
  protocol changes. Do not silently reinterpret `T1`.
- This repository owns desktop setup, UI behavior, packaging, and dashboard
  releases. The SCV2 repository owns firmware behavior, hardware interfaces,
  USB CLI command semantics, and the emitted telemetry schema.
- Run the source self-test, headless UI smoke test, Windows package build, and
  packaged self-test for dashboard changes.
- Do not commit virtual environments, PyInstaller output, executables, or
  checksums.
- USB CLI commands can control physical hardware. Do not infer wiring; require
  the human to specify which physical pin connects to each signal or device.

- Close running SCV2 dashboard instances when replacing the app, then overwrite
  `SCV2-Dashboard.exe`. Do not create alternate-named executables for development builds.
- Test Lab uses one experiment selector and one algorithm selector. Selecting an
  experiment applies it immediately and preserves the selected algorithm and seed.
  Keep CLI and Lab retention experiments on the shared simulation experiment code.
  Verify actual controls, readable rendered layouts and exported plot/data parity.
