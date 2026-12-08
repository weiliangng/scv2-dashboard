# Setup tab and board bring-up plan

Status: Setup implemented, 2026-12-09; physical qualification of the new UI remains.
The original design below is retained as the specification. Existing UART/CAN
arbitration and fast control are preserved. See [SETUP.md](SETUP.md) for the
controls actually shipped and operating instructions.

## Delivery status

- Tested STM32 and ESP binaries, matching source, target profiles and hashes
  are committed directly to their respective `releases/bringup-2026-12-09`
  directories, per user instruction. No CI/release tags were used. The paired
  dashboard manifest pins immutable commit URLs. Published bytes were downloaded
  again and matched to the bench-tested hashes.
- D1 identity/evidence, bounded ESP capture, unique AP/status and wired/wireless
  interoperability were implemented and physically checked with bus power off.
- Setup now contains Prepare, Program, Connect, Check board and Calibrate. It
  uses the existing transport, raw recorder and USB calibration controller.
  Guarded programmer workers, target rechecks, persistence backups, allowlisted
  option changes, pinned tool provisioning, opt-in Wi-Fi/recovery, revision-aware
  port markers, stale state, sampled stability guidance and report export exist.
- UI/programmer failure paths are tested with fake targets. Real downloads and
  helper/version checks pass. STM32 existing-board inspect/backup/program/
  verify/reconnect now also passes physically through Setup, with map/evidence
  retained and no additional journal entry on the corrected handoff. Factory-
  blank bring-up still needs its own hardware walkthrough. ESP inspection,
  full-image programming/verification and USB boot identity now also pass after
  a USB power-cycle. Powered robot accuracy/EMI/range and stability
  thresholds remain unqualified. See [validation notes](SETUP_VALIDATION_2026-12-09.md).
- Accepted-window regressor/event emission is **deferred**, not synthesized by
  the dashboard. The tested MCU has only 928 linker-free RAM bytes; extending
  that protocol needs its own measured stack/RAM/timing review. This delivery
  exports full T2/D1 raw ingress and labels its limited auditability. D1/T2 count
  changes cannot recreate an observation's original regressors or response.
- Version/build hashes have no semantic ordering. Program explicitly shows the
  previously observed/selected identity and asks for review before any write;
  it does not silently treat an unknown hash as an upgrade. Local manifest
  import remains restricted to the reviewed targets/layout and pinned origins.
- Windows automatic onboarding currently requires English netsh output; denied
  permissions/localized output fail to the manual Wi-Fi path. Bridge HTTP status
  is an explicit, aged snapshot rather than continuous background polling.

## Intended experience

One beginner-friendly **Setup** tab guides the user through five stages:

1. **Prepare** — find tools, obtain a tested firmware bundle, identify hardware.
2. **Program** — program and verify the STM32 and optional ESP bridge.
3. **Connect** — USB or wireless telemetry, with the same board view and checks.
4. **Check board** — inspect ports, faults, source arbitration, and measurement freshness.
5. **Calibrate** — drive the robot, assess evidence and stability, save a report.

Use a persistent stage list, one primary action for the current stage, and an
expandable technical log. Show completed, blocked, optional, and retryable steps.
Already programmed boards can skip programming after identity/version checks.
USB-only operation can skip the ESP and Wi-Fi stages. Do not require wireless
before calibration can begin. No automatic power-stage enable or test load.

Reuse the existing connection owner, recorder, parser, and calibration actions.
Setup becomes the guided entry point for board calibration; advanced pages link
to it rather than acquiring separate connection controls or calibration state.
Test Lab remains the simulation workspace. Keep one live session per STM32 UID;
deduplicate observations if USB and wireless carry the same stream.

## What exists and what must change

- SCV2 already provides T1/T2 telemetry, adaptive learning, USB calibration
  reset/export/import/checkpoint commands, fault protection, and flash persistence.
- The bridge already forwards telemetry over TCP. Its current Wi-Fi SSID and
  password are shared constants. It needs stable per-unit discovery, its own
  identity/status response, and forwarding for new diagnostic records.
- The dashboard already records ingress and shows learning parameters. It lacks
  integrated programming, dependency setup, network onboarding, and a board map.
- Normal telemetry does not contain enough excitation/evidence diagnostics to
  certify that both gains are identified. USB runtime diagnostics cannot serve
  as the wireless solution because the bridge's telemetry path is receive-only.
- Public releases are behind the local working trees. As checked on 2026-12-09,
  SCV2's latest published release is `dashboard-v1.0.2` (September 3), and the ESP
  release is `v2.1.0-scv2-tcp-100ms` (September 18). Local changes must be reviewed,
  tested, and released before a beginner's automatic download can include them.

## Prepare: tools and one compatible bundle

The desktop app should not require Git, an STM32 IDE, PlatformIO, or a compiler.
Find a supported CubeProgrammer CLI installation (including CubeCLT), validate
its version by executing it, and offer a guided official installer if absent.
Provide a browse-to-installed-tool and manual installation fallback. Detect the
ST-LINK and relevant serial drivers, with actionable missing-driver messages.
Bundle or provision a pinned standalone esptool helper with its license notices
and required source availability; keep programming subprocesses off the UI thread.

CubeProgrammer is free but not open source. Its CLI supports automation. The
installed package's SLA0048 allows redistribution under conditions and contains
additional third-party terms: proprietary does not by itself mean bundling is
forbidden. Start with an official-installer bootstrap flow, retaining ST's license
acceptance and any necessary download/login steps. Review the exact distribution
before offering an offline combined installer; do not copy selected DLLs and
assume that constitutes a supported redistributable. Normal operation should
not require running the entire dashboard as administrator; an installer/driver
may request elevation separately.

Use **one tested bundle manifest** referencing both firmware images, rather than
two independent `latest` downloads. The dashboard release can host the manifest;
each firmware repository owns its own published assets. Include:

- bundle/schema version, dashboard compatibility, telemetry protocol versions;
- each firmware's source commit, build identity, target chip/hardware revisions;
- immutable release asset URLs, lengths, SHA-256 hashes, flash layout;
- STM32 option-byte allowlist and values, application/persistent region boundaries;
- ESP chip/flash-size requirements and whether the binary is a complete image.

Download and verify everything before joining the bridge AP, which may remove
Internet access. Cache by hash for retries/offline reuse. Hashes detect corrupted
downloads; trust also depends on the release source, with manifest signing a
later distribution improvement. Refuse incompatible targets and silent downgrades.
An advanced local-build import must show its commit/build identity and dirty or
unreleased status. Never `git pull` over a user's working tree from Setup.

For the ESP repo, add a pinned build environment and release CI producing a
complete flash image plus manifest/checksum. SCV2 already has a firmware release
workflow; establish a tested firmware tag containing the current fixes. Publish
a bundle only after both images pass interoperability checks.

## Program: identify, verify, then prove boot

Require a specific user confirmation that the DC bus is off before an operation
that programs/resets the STM32. This confirmation must be near the action. A
factory-blank board cannot first supply telemetry, so initial programming uses
the user's confirmation and programmer identity checks; after boot, inspect
bus voltage, UVLO, and SWEN. Never infer that a disconnected COM port means safe.

STM32 transaction:

1. Identify ST-LINK, MCU part/flash size, and STM32 UID; avoid fixed COM numbers.
2. Read/back up option bytes and relevant persistent state into a per-device report.
3. Display the firmware target and exact option-byte differences to be applied.
4. Program/verify only application pages; preserve calibration and crash storage.
5. Apply/read back the allowlisted option-byte changes, reset, then reconnect USB.
6. Verify the application's expected build identity, same UID, fresh telemetry,
   reset/fault status, and safe startup state. Programmer success alone is not boot proof.

For the current G431 profile, the tested boot settings include `nSWBOOT0=0`,
`nBOOT0=1`, and `nBOOT1=1`. Apply only differences in a versioned, reviewed target
profile. Do not clone every option byte or change RDP, OTP, or security settings.
Current persistence is in crash pages 58–59 and EEPROM-emulation pages 60–63;
validate these boundaries against the selected firmware/linker profile. No
default mass erase. Busy ports, wrong chips, interrupted flash, and failed boot
need distinct retry instructions and a retained transcript.

ESP transaction: identify chip/MAC/flash size, flash the manifest's exact image
and offsets with esptool verification, reset, and check the bridge's own firmware
identity. A complete image at address 0 is different from an application-only
image at its partition offset; never guess. Do not burn ESP eFuses for this flow.
Have a physical BOOT/RESET fallback if the particular module cannot auto-reset.
An AP appearing does not prove that the STM32 UART stream is working.

Use SWD for explicit programming/recovery, not continuous health polling during
robot operation. Close/reopen transport ownership cleanly around programming.

## Connect: stable identity and opt-in Wi-Fi

Generate a stable unique AP name from the ESP's MAC, for example
`SCV2-Bridge-A1B2C3`. One generic binary can do this at boot; no per-device firmware
build is needed. A shared debugger password is acceptable for this first flow,
with an optional persistent override. Read the MAC during USB flashing to know
which AP to join. Replace or disable the currently unauthenticated OTA service
before treating a shared-password AP as the normal setup path.

Add a small bridge-owned status/hello endpoint containing stable device ID,
bridge firmware identity, boot ID, uptime, UART receive age, and drop counters.
Keep this distinct from the STM32's identity and freshness. Persist an explicit
ESP-to-STM32 pairing after receiving the STM32 UID; handle swaps as a new pairing.

Only change the PC's network when the user invokes **Connect to bridge Wi-Fi**
and grants permission. Show the current and target SSIDs, remember the previous
network, and offer restoration on completion/failure. Use a current-user WLAN
profile; do not change system-wide network settings unnecessarily. Windows can
require location consent for Wi-Fi discovery/status APIs, so explain access
denied and provide a manual-connect path. Opening Setup must not switch Wi-Fi.

Track association, bridge reachability, TCP connection, bridge heartbeat, and
fresh STM32 telemetry separately. Wired and wireless then feed the same normalized
device state, board diagram, calibration assessment, and host recorder.
Wireless remains receive-only for STM32 control/calibration mutations. Existing
reset/load/checkpoint actions remain USB-only and keep their safety checks.

## Check board: connector diagram and source policy

Use the existing PCB rendering and labelled photographs from SCV2's hardware
knowledge base as the starting point. Confirm the actual board revision and
connector orientation before assigning physical hotspots. Use an SVG overlay
with a revision-specific connector map, and provide keyboard/click access to
the same details as hover. No guessed pin-to-signal wiring.

Each hotspot shows a short label, status icon, measurements, units, freshness,
and a plain-language reason. Stale or unavailable measurements become grey with
their age; never leave an old green reading looking live. A transport outage
means the remote board state is unknown, not that every remote connector failed.

| Connector | Proposed presentation | Measurement/interpretation limits |
| --- | --- | --- |
| Capacitor XT30 | Yellow near 0 V, progressively green through the usable range; mark runtime charging ceiling; amber above that ceiling; red at OVP | Normal maximum is 26.3 V and may be derated. The 30 V threshold is OVP, not the target. Show voltage, measured cap current, SWEN and charging/discharging/blocked reason. |
| Bus XT30 | Red during firmware UVLO or OVP, green when voltage is accepted | UVLO enters at 10 V and exits at 11 V. Use firmware status so the GUI preserves hysteresis. Show voltage; any input-current estimate must say estimated. |
| Load XT30 | Green at 0 W through red at +300 W; signed numeric power; distinct blue indication for regeneration | Show measured load current and defined power calculation/filtering. Do not hide negative load as zero. |
| CAN | Green when link evidence and power/energy feedback are fresh; yellow when link evidence remains but those packets are missing/stale; red for known bus-off; grey for no evidence/unknown | Software cannot prove cable insertion. Explain recent RX/ACK evidence and ages; distinguish startup default 50 W from held last budget minus 5 W. |
| UART | Green when selected and fresh; grey when unused/standby; explicit red missing-source warning when neither external source is usable | Fresh UART power AND energy currently takes priority over CAN. Preserve that policy; show active source reported by firmware, not a GUI reconstruction. |
| STM32 USB | Distinguish device enumerated, COM open, and fresh telemetry | A present cable/device is not the same as this app owning the port. USB CDC is distinct from the external command UART. |
| ESP/wireless | Distinguish associated AP, responding bridge, and fresh STM32 stream | Bridge alive with no STM32 data is an amber UART-stream issue, not a healthy board connection. |

Show **Active input: UART / CAN / held CAN / startup default / local mode /
protection** beside the diagram, with feedback age, effective budget, PI/learning
enabled/frozen state, and the firmware's reason. Protection can override source
availability. Standby links need not be marked failed. During packet dropout,
describe existing held-budget behavior; do not imply that feedback is still live.

Telemetry can establish measured conditions and communication evidence. It cannot
certify polarity, mechanical insertion, or an uninstrumented current. Zero volts
or amps alone is not proof of incorrect wiring. Current firmware also reports
cap/output current as zero when SWEN is off; distinguish that from an independently
validated zero-current measurement, and distinguish current command from current sensor.

## Calibrate: show evidence, stability, and persistence separately

Show four parameters, grouped by charge/discharge: gain, current offset, evidence
count, weighted current spread, gain-eligibility, and current gate/rejection reason.
Use states such as **collecting offset**, **needs varied current**, **learning**,
**stable on observed range**, **validation needed**, and **saved to board**.

An unchanged gain of 1.0 is not a pass if it never became eligible. Current gain
eligibility includes five previous direction-specific windows and weighted spread
of at least 0.6 A, in addition to other learner gates. Read requirements/status
from the firmware diagnostics/profile rather than silently hard-coding a second
learner in the dashboard. Display unmet gates in plain language.

Guide the user to repeat acceleration, stop, and reversal with useful charge and
discharge currents. Idle time, rail-limited behavior, stale feedback, and windows
that do not qualify must not advance a learning completion timer. Do not promise
that a minute is sufficient; readiness depends on the measured evidence.

Initial proposed stability heuristic: inspect the last 20 informative qualifying
updates per direction; gain range below 0.005 and offset range below 0.02 A, with
gain eligibility and useful operating coverage. These numbers are proposed UI
criteria requiring validation on real runs, not existing accuracy guarantees.
Check normalized residuals against reported uncertainty and flag parameter bounds.
Validate on a separate run with different load patterns. Strong historical evidence
can suppress parameter motion, so small motion alone cannot establish accuracy.

Add a small, explicitly versioned diagnostic record for identity, runtime limits,
source state, excitation and learning gates, used over USB and wireless. Keep the
existing T1/T2 field contracts fixed. Add accepted-window evidence records with
sequence, regressors/response, uncertainty/weight, direction on-times and map
version, plus bounded rejection counters/reasons. This makes future quotations
auditable: T2's cumulative count is not a history of individual observations.
The host logs those records; the MCU keeps bounded accumulators/pending snapshots,
not an ever-growing observation log. The ESP must explicitly forward these records.

Use a small diagnostics snapshot API. Do not copy the whole learner object onto
the telemetry task's already constrained stack. Measure flash/RAM/stack and timing
before enabling new records; use low-rate summaries and window-rate events.
No new work in the 50 kHz ISR and no learner/control-policy copy in Python.

Reuse USB calibration reset/local export/import/checkpoint controls. Never reset
learning merely by connecting a new dashboard. Show RAM state versus last committed
checkpoint and wait for the firmware's verified save acknowledgement. Existing
save policy requires low load for a sustained interval and switching off; a button
press can mean queued rather than already persistent. Export a per-device report
with identities, firmware hashes, option-byte verification, health, telemetry,
accepted-window evidence, calibration and checkpoint generation.

## Ownership and delivery order

| Repository | Owns |
| --- | --- |
| SCV2 | Hardware/option-byte profile, identity and diagnostic protocol, source/protection/learner semantics, persistence rules, MCU size/stack/timing verification, firmware releases. |
| ESP-Serial-Bridge | Stable AP provisioning, bridge status/identity, supported record forwarding, bounded buffering, reproducible flash image and release manifest. |
| scv2-dashboard | Guided Setup UI, bundle resolver/cache, tool discovery/install orchestration, programming subprocesses, opt-in Windows Wi-Fi, normalized display/logging, reports and packaging. |

Delivery order:

1. Agree target profiles and diagnostic/manifest contracts; review current local
   changes and establish a known-good release baseline.
2. Implement firmware/bridge identity and diagnostics; prove bounded runtime cost
   and wired/wireless parity. Publish tested candidate images.
3. Implement dependency/download/programming backends and transaction reports;
   exercise them before attaching the beginner UI.
4. Add Setup stages, board hotspots, source-state view and optional Wi-Fi helper.
5. Add evidence-based calibration progress and integrated export; package and
   perform the end-to-end new-board and already-programmed-board walkthroughs.

Acceptance checks include missing tools/offline cache, incompatible/wrong board,
busy/moving COM ports, interrupted flash, option-byte mismatch, successful flash
but failed application boot, ESP alive with missing STM32 UART, denied Wi-Fi
permission, network restoration, stale/lost telemetry, healthy CAN with missing
power/energy packets, UART priority, idle/one-direction/insufficient-excitation
calibration, unsaved changes, and no duplicate counts over dual transports.

Verify automatic ingress logging and exported evidence against what the Setup
page displays. Run dashboard source tests, source self-test, headless UI review,
canonical package build, and packaged checks for implementation changes. Check
firmware memory/stack/CPU headroom and existing regression suites. Perform physical
flashing/recovery checks with bus-off confirmation; never use bring-up as an
unattended powered load experiment.

## References inspected

- [ST CubeProgrammer FAQ](https://dev.st.com/stm32cube-docs/prog/2.23.0/en/docs/markup/CubeProg_FAQ.html): free/proprietary and automation capabilities.
- Installed CubeProgrammer `doc/license.txt` (SLA0048 rev 6) and `doc/Additional_Licence_Terms_STM32CubeProg.html`: version-specific distribution terms.
- [Microsoft Wi-Fi access/location changes](https://learn.microsoft.com/en-us/windows/win32/nativewifi/wi-fi-access-location-changes).
- [Espressif flash/image commands](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html).
- [SCV2 published release](https://github.com/weiliangng/scv2/releases/tag/dashboard-v1.0.2) and [ESP published release](https://github.com/weiliangng/ESP-Serial-Bridge/releases/tag/v2.1.0-scv2-tcp-100ms).
- Local SCV2 `Core/Src/scap_io_owner.c`, `Core/Inc/app_constants.h`, firmware diagnostics/provisioning reports, and `knowledge-base/notion-rm8708a` board assets.
- Local ESP `config.h`, `scv2_wireless.h`, build configuration, and dashboard connection/calibration/protocol implementation.
