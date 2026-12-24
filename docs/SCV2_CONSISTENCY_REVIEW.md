# Dashboard / SCV2 consistency review

Scope: README, the three main pages, telemetry parsing, recording/export,
calibration controls, bundled firmware metadata and SCV2's current source/docs.
Dashboard runtime baseline: `2aae6954e4db05bbbb248763e92fbf8d5f412a1c`.
SCV2 baseline: `f6f05703e86ceca4f98c3bac7137c45aa5620fd6` (`can doc`).
Existing local SCV2 edits were inspected where relevant and left untouched.
This was a read-only firmware review, not another programming or powered test.

## Remaining mismatches / follow-ups

| Priority | Finding | Evidence and effect | Disposition |
|---|---|---|---|
| P1: version-sensitive | Setup's default image pair predates current T4/D2/L1 firmware | [bundle.json](../firmware/bundle.json) pins `bringup-2026-12-09`, STM32 T2/D1 and an older ESP image. Current SCV2 emits T4/D2/L1; the newer ESP allowlist forwards them. Programming the default bundle intentionally installs the older pair. | README now states the distinction. The tested pinned images were not silently replaced. Refreshing the bundle needs a separately verified matched image pair and updated identities/checksums. |
| P2: misleading technical labels | Some Setup/calibration text still names T2/D1 when D2/T4 is accepted | `AdaptivePage._render_evidence` says “D1 received” for a parsed D2 record. Setup's pairing prompt asks for T2/D1 while it uses the common parsed identity fields. These strings can suggest the wrong schema, although the main measurement pages parse T4. | Highlighted here; no runtime UI change made during this documentation task. |
| P2: firmware documentation drift | SCV2's general CLI guide still documents old referee-fit operations | Its `CLI_GUIDE.md` describes `learn set` and gain/offset reset/import. Current `usb_cli_cmd_learn` rejects unknown subcommands with “referee map removed”; `docs/LOCAL_ONLY_IDENTIFIER.md` correctly describes local-only reset/checkpoint behavior. | README uses current code/local-only contract and does not repeat the legacy instructions. The firmware repository's guide remains a follow-up. |
| P2: timing estimate to investigate | Recorded ADC-rate estimate differs from the compile-time nominal | The final captured `adc_hz` is 24,725 Hz versus `SCAP_ADC_ISR_HZ=25000` (about 1.1% lower). `main.c` estimates this from sequence-count increments and HAL milliseconds; it is not an independent instrument reading. | README says nominal 25 kHz. No cause is assigned or timing configuration changed; verify the trigger/counting/timebase against a physical timing measurement before treating the difference as a defect. |

“Potential inconsistency” here is not a diagnosis of failed hardware or a claim
that the recorded MCU build equals the reviewed Git commit. The trace reports
build tag `127CEEC2`; it does not carry a complete source revision manifest.

## README/HUD guidance corrected

The follow-up connection cleanup removes the live UDP receiver, selector and
CLI options. USB serial and timestamped TCP are the two supported inputs.
[Bridge connection instructions](BRIDGE_CONNECTION.md) now follow ESP commit
`90e4d72`, including the generated AP SSID, password, endpoint and single-client
restriction. Setup can join an already-programmed bridge without first
downloading firmware; its Wi-Fi confirmation and restoration remain in place.

| Previous statement | Checked behavior / replacement |
|---|---|
| T1-only introduction and demo screenshots | T1/T2/T3/T4 measurements and D1/D2/L1 diagnostics are accepted; screenshots now replay actual recorded T4 bytes. |
| The latest public release may predate Setup | v2 and v2.1 contain Setup and the standalone desktop. The older object is the pinned firmware bundle, not the dashboard UI. |
| Graph redraw is 15 Hz; live plots start paused at 2 Hz | `GRAPH_REFRESH_HZ=5.0`, the checkbox says “Live plots (5 Hz)”, and it starts checked. README now matches these settings. |
| Separate Board calibration tab and four-parameter reset/import for current firmware | Calibration is under Setup → 5 Calibrate. T4 disables referee-map file import/export and resets/checkpoints the local identifier. |
| 50 kHz ADC/learner stream implication | `SCAP_ADC_ISR_HZ=25000`; debug records remain slow snapshots, not all ISR samples. |
| HUD re-runs UART/CAN arbitration or derives the held setpoint | Source is reported `decision`; CAN policy is `feedback`; the displayed budget is untrimmed and separate from `pset_W`. No desktop holdover/PI correction is applied. |
| Old Values/Status tab names and CAN_TELEMETRY.md link | Main pages are HUD, Graphs and Readouts. The firmware document is now CAN_PROTOCOL.md. |

## Differences that are intentional, not protocol faults

- **Three energy quantities:** the HUD uses a nominal voltage-derived 5 F energy
  estimate; Readouts has the firmware integrator `cap_energy_mJ`; Graphs can show
  the selected referee's virtual 0–60 J buffer. They need not agree numerically.
- **Nominal versus runtime ceiling:** HUD energy scale stays at 26.3 V while
  `vcap_max_mV` can be derated by the board. The runtime ceiling is a separate
  control/status value, not a reason to reinterpret the nominal bar as permission
  to charge further.
- **Different power values:** reported input budget, control-task `pset_W`,
  `Vbus × Iload`, `Vcap × Iout`, and derived requested converter power are distinct.
  In the captured final sample the reported budget is 50 W and setpoint is 45 W.
- **Different clocks/rates:** debug telemetry has a 10 ms schedule. `main.c`
  replaces a measurement slot with L1 every 500 ms and compensates its sequence
  counter; D2 is appended separately. About 98 T4 samples/s with no sequence gaps
  is therefore expected. CAN 0x077's nominal 500 Hz cadence and 5 Hz graph redraws
  are different rates.
- **CAN load versus desktop load:** the CAN frame uses the firmware's averaged
  load power, unsigned clamping and quantization. The desktop calculates signed
  snapshot load, and HUD adds a 20-sample boxcar average. It is not a CAN decoder.
- **Enable versus electrical operation:** `swen_req`, reported GPIO `swen_out`,
  and a physical switching waveform are different evidence. The screenshots do
  not certify converter operation, current calibration or identifier accuracy.
- **Checkpoint acknowledgement versus completion:** `learn save` queues work.
  Current firmware requires a quiet load window, the internal output request and
  actual SWEN off (not necessarily the upstream `swen_req` field), and
  its additional UVLO-or-fresh-energy eligibility before saving. The dashboard
  checks checkpoint generation/dirty state rather than treating “queued” as saved.

## Source cross-checks

Firmware paths below are in the
[SCV2 baseline](https://github.com/weiliangng/scv2/tree/f6f05703e86ceca4f98c3bac7137c45aa5620fd6):

- `Core/Src/main.c`: T4 field emission, diagnostic scheduling, UART1 baud.
- `Core/Inc/app_constants.h`: 25 kHz ISR, voltage/current limits, freshness and timing.
- `Core/Src/scap_io_owner.c`, `scap_power_policy.c`, `can_protocol.c`: selection,
  feedback phases, CAN link versus command freshness, and output gating.
- `Core/Src/scap_referee.c`, `Core/Inc/scap_persistence_policy.h`: checkpoint eligibility.
- `Core/Src/usb_cli.c`, `docs/LOCAL_ONLY_IDENTIFIER.md`: supported local-only commands.
- `CAN_PROTOCOL.md`: 0x067 commands versus 0x077 electrical/status frames.

Dashboard paths: `telemetry_schema.py`, `scv2_dashboard.py`, `can_status.py`,
`hud.py`, `hud_config.py`, `board_hud.py`, `adaptive_page.py`,
`board_calibration.py`, `session_capture.py`, `setup_page.py`, and `firmware/bundle.json`.

## Recorded screenshot verification

The selected closed session has no decoder errors in the full recording. Its
150–179 s screenshot interval contains 2,842 T4 measurements, 58 L1 records and
29 D2 records, with no T4 sequence gaps. The renderer uses the production parser,
HUD, graph history and Readouts widgets; no values are synthesized, interpolated
or rewritten. Only the absolute receipt clock and documentation playback banner
are adjusted for offline display. USB/Wi-Fi correctly remain offline.

See [capture provenance](images/trace-playback-provenance.json) and
[`scripts/render-readme-traces.py`](../scripts/render-readme-traces.py).
Raw traces and per-device credentials are not part of this change.
