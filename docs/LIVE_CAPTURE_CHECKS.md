# Live capture and rendering checks, 8 December 2026

The UI starts live plots paused. A visible plot can be refreshed once or updated
at 2 Hz. Recording and numeric status remain independent of that choice. The
shared simulator and firmware control algorithms were not changed by this UI
update.

## Physical USB check

The real dashboard source connected to COM4 through its normal Connect action.
DC bus was off, UVLO active and SWEN off. It automatically opened a session,
received for 25 seconds, exported without stopping recording, continued for two
more seconds, then closed the connection and flushed the session.

- Exported prefix: 2,080 complete records, all 93 T2 fields, zero sequence gaps
  or decoding errors. Raw ADC values and applied DAC/DIR/SWEN were present.
- Final stopped session: 2,310 records, zero sequence gaps, zero decode errors,
  zero recorder drops and `complete: true`.
- UI history intentionally discarded old display records during synchronous
  export. The upstream recording still retained the full sequence.
- An earlier independent run exported 2,081 complete records with the same
  no-loss result and capture continuing afterward.
- The connected layout was rendered and inspected at 1280×800, including long
  sequence/drop counters. Status labels now wrap on a separate row instead of
  widening the transport toolbar.

Local evidence is in ignored `.build/live-capture-review/verification.json`,
`complete-capture/telemetry.csv`, `paused-live.png`, and the referenced `sessions/`
directory. This checks capture from an idle/UVLO board, not behavior under load.

## Rendering cost

Using the user's original 20,258-row export, the former hidden Lab tick rebuilt
all traces every 100 ms, with a measured median of 192.6 ms including Qt event
processing. This could leave the UI continuously behind.

The new live display buffer is limited to 6,000 rows and Lab plots use at most
the latest 60 seconds. Hidden plots and paused plots do not call `setData`.
In the final local benchmark, tick/event processing medians after initial
painting were 0.17 ms hidden and 0.34 ms visible/paused. Opt-in visible redraws
still cost about 70.5 ms on this machine, but occur at most twice per second.
These are local sampled UI timings, not portable performance guarantees.
Full recordings and completed simulation exports are not truncated by display
limits. Raw session export streams records instead of duplicating the full
decoded run in memory.

## Regression checks

- 55 dashboard unit tests pass, including snapshot boundaries while capture
  continues, complete field export independent of the UI ring buffer, paused
  and hidden drawing, bounded visible history, and connected 1280-pixel layout.
- T1/T2/W1 parser/CLI source self-test passes.
- Actual Lab controls complete a short simulation, with batch results and
  matching data/plot export. The previous 21,000-row retention result also
  renders and exports with matching traces in the updated layout.
- Source headless startup passes. Windows packaging overwrites the canonical
  `SCV2-Dashboard.exe`, closing existing dashboard instances first.
- The final packaged self-test and headless UI startup pass. Its native-C
  simulator fixture returns 500 rows, seven accepted learning windows and a
  nonzero learned offset, with no buffer depletion in that short fixture.

The companion firmware's measured scheduling correction, memory/learning checks
and unresolved original crash trigger are documented in
[SCV2 runtime diagnostics](../../scv2/docs/RUNTIME_DIAGNOSTICS_2026-12-08.md).
