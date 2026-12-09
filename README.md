# SCV2 Dashboard

Desktop telemetry and USB CLI client for the SCV2 supercapacitor controller.
The application accepts SCV2 `T1` telemetry over USB serial, a receive-only
UART adapter, or the ESP Serial Bridge's timestamped TCP stream (legacy UDP
is also supported).

## Run the released application

Download `SCV2-Dashboard.exe` and `SCV2-Dashboard.exe.sha256` from the latest
GitHub Release. Verify the checksum, then run the EXE on 64-bit Windows 10 or
11. It bundles Python, Qt, pyserial, NumPy, and PyQtGraph. The unsigned in-house
executable may show a Windows SmartScreen warning.

Only one application can own a COM port at a time. Close serial terminals and
other dashboard instances before connecting.

The **Setup** tab now guides tool preparation, verified firmware downloads,
bus-off programming, connection/port checks, and calibration evidence. It reuses
the existing transport and USB calibration owner. Firmware images are committed
directly in the two firmware repositories; [firmware/bundle.json](firmware/bundle.json)
pins the tested pair by commit and SHA-256. No firmware release tag or CI build
is required for these downloads. The latest public dashboard Release may still
predate Setup; run/build this source or use the updated local canonical EXE.

## Run from source

Install `uv`, then run from the repository root:

```powershell
uv venv --python 3.14 .venv
# Clone scv2 beside scv2-dashboard first; requirements install its shared package.
uv pip install --python .\.venv\Scripts\python.exe -r .\requirements-build.txt
.\.venv\Scripts\python.exe .\src\scv2_dashboard.py --self-test
& ".\Start SCV2 Dashboard.cmd"
```

A conventional Python 3.14 installation also works: create `.venv` with
`python -m venv .venv`, then install `requirements-build.txt` with the virtual
environment's `python -m pip`.

See [docs/SETUP.md](docs/SETUP.md) for detailed fresh-PC setup, connection
behavior, offline installation, packaging, releases, and troubleshooting.

Useful options:

```text
--port COM8
--baud 115200
--transport serial|udp|tcp
--udp-port 14551
--tcp-host 192.168.4.1
--tcp-port 8881
--packet-timeout 3.0
--demo
--exit-after SECONDS
--self-test
```

Options preselect the UI controls; they do not automatically connect.

## HUD

The HUD tab combines a yellow voltage-derived capacitor-energy bar with a
green/red potential-power overlay, plus an independent measured output-current
strip. The supplied board render, voltage/load gauges and link/protection
lights replace the lower information forms. Hover or click for details. All
instruments share the energy bar's refresh cadence. See [docs/HUD.md](docs/HUD.md)
for the firmware-derived scales and the T1 versus CAN load-power distinction.

The screenshot below uses the built-in demo telemetry; no controller is
connected.

![HUD with unchanged energy/current bars, board render, gauges and check lights](docs/images/hud-demo.png)

## Live graphs

The Graphs tab uses a 30-second oscilloscope-style sweep in a 2-by-2 layout.
At the end of each pass, the plotted history is cleared and a new trace begins
at zero. It redraws only while visible, at no more than 15 Hz, and plots virtual
CAN/UART energy, capacitor voltage, chassis power, active referee power limit,
capacitor power, and requested power. `P_Limit` overlays `P_Chassis` only when
the active UART or CAN command is valid and fresh. PyQtGraph clips data outside
the visible time range and uses peak-preserving automatic downsampling when
zoomed out.

![Graphs tab showing the 30-second sweep for virtual energy, capacitor voltage, chassis/referee power, and capacitor/requested power](docs/images/graphs-demo.png)

The vertical axes are fixed so changing values do not rescale the plots:
virtual energy is 0 to 70 J, capacitor voltage is 0 to 30 V, the combined
chassis/referee-power plot is -50 to 400 W, and the combined
capacitor/requested-power plot is -260 to 260 W.

Virtual energy is shown only when the active control decision is CAN or UART
and the corresponding energy value is valid and fresh. An unavailable value
creates a gap rather than being displayed as zero.

## Test Lab

Select an experiment and algorithm in one panel, then run. Scenario selection
applies immediately without resetting the algorithm or imported calibration.
Test Lab includes the 60 s startup drive and the same continuous 210 s
calibration/retention sequence used by CLI validation, with an optional
frozen-calibration comparison. Results show control, gains/offsets with injected
references, learning diagnostics and retention drift. Export creates a report
from the displayed plots and exact data. Real robot recording/playback has its
own passive workspace. See [the Test Lab workflow](docs/TEST_LAB.md).

## Board calibration

Connect the board's **USB COM port** with USB telemetry enabled, then open
**Board calibration → Calibration...**:

- **Reset learned calibration and history** returns both gains to 1 and both
  offsets to 0, clears the learner's accumulated evidence/counters, and saves
  the reset into both alternating board checkpoints so fallback cannot restore
  the previous learned history.
- **Save calibration map to file...** reads the current four parameters over
  USB and saves a local JSON file without writing board flash.
- **Load calibration map from file...** restores those parameters with fresh
  learning history and saves them to the board.
- **Save checkpoint to board** preserves the running map and its full evidence
  using the existing firmware checkpoint command.

Reset/load require **DC bus off (UVLO active) and SWEN off**. They automatically
back up the previous map in `calibrations/` beside the app before changing it.
Map files contain the four learned parameters and base DAC calibration identity;
they do not contain the information matrix or restore old observation history.
Loading requires the same USB board serial and matching base DAC seed.
Base ADC/DAC calibration is not reset by these actions.

The dashboard verifies a newer, clean board checkpoint before reporting
reset/load/save complete. Saving waits for measured load magnitude below 10 W
for 3 s and SWEN off. A queued request or RAM-only update is not reported as
durable completion. These actions are disabled over Wi-Fi/UDP, without fresh
T2 telemetry, and while another calibration operation is active. Existing
firmware commands are reused; no firmware update is needed.

## Connections

- Board USB CDC: select USB serial. The displayed 115200 baud value is a host
  convention; USB CDC does not use it as a physical baud rate. With automatic
  USB telemetry enabled, the dashboard sends `telemetry on` while connected.
- External UART receiver: SCV2 USART1 transmits at 921600 baud, 8-N-1. This is
  receive-only and does not support USB CLI commands.
- ESP Serial Bridge: select **Wi-Fi TCP (100 ms)** and connect to
  `192.168.4.1:8881`. Requires the bridge's `SCV2_WIRELESS_TCP` build: it captures
  each UART1 record with ESP time, then transmits batches every 100 ms. The graph
  and displayed ESP sample rate use capture timestamps only, preserving the
  roughly 10 ms spacing and any actual jitter or gaps regardless of PC receipt
  time. All records enter history and HUD averaging; cards show the latest.
  TCP automatically reconnects. USB and direct serial still accept plain `T1`.
- Legacy ESP UDP: select **UDP listener**, port `14551`, for old raw-stream
  firmware. This mode is not timestamped or retransmitted.

The TCP HUD's live indicator describes reception, with unknown absolute delivery
age stated in its tooltip. Without clock synchronization, absolute delivery age
is unknown. PC time is used only for
wireless connection/receipt timeouts, never to construct the wireless graph.
Hover over **ESP: â€¦ Hz** for the bridge queue age and drop/error counter.

Before hardware testing, a human must confirm the actual pin-to-signal wiring,
logic voltage, and common ground. Do not infer the physical connection from
repository configuration alone.

## Build the Windows executable

After installing `requirements-build.txt` into `.venv`:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-dashboard-exe.ps1
```

The script creates `SCV2-Dashboard.exe` in the repository root and runs its
built-in self-test. Generated executables and PyInstaller directories are
ignored by Git.

## Releases

Push a version tag such as `v1.1.0`. GitHub Actions tests and packages the
dashboard on a clean Windows runner, produces a SHA-256 checksum, and creates
or updates the matching GitHub Release. Pull requests and pushes to `main` run
the source, UI, and packaged executable checks without publishing a release.

Historical `dashboard-v1.0.x` tags and releases remain in
[weiliangng/scv2](https://github.com/weiliangng/scv2).

See [docs/PROTOCOL.md](docs/PROTOCOL.md) for the firmware-facing contract.


## Learned board calibration

Current T2 firmware reports the live learned map in **Board calibration**:
charge/discharge gains and offsets, applied DAC A/B, PI state, packet holdover,
map/checkpoint versions, uncertainty and saved/pending status. **Save learned
checkpoint** sends `learn save` through the existing USB command transaction;
the STM32 waits for a quiet SWEN-off window. T1 recordings are still supported
and explicitly show that calibration is not reported.

Healthy-CAN command gaps use 50 W before the first command or the last received
budget minus 5 W afterward. Learning/PI integration freeze and the fast learned
map remains in use. Complete link loss retains shutdown/source arbitration.
Graphs/HUD and recorded T2 measurement exports reflect these separate states.
The simulator defaults to the exact C PI/weighted fit via its native library;
build `../scv2/simulation/build-policy-test.ps1` before source simulation or packaging.

## Recording and plot updates

**Connect** now starts a complete ingress recording automatically in `sessions/`
beside the executable (or in this repository for source runs). It captures serial,
UDP or TCP bytes before display buffering/discards. **Test Lab → Robot sessions**
can start a new recording in another folder, stop recording, or open a saved one.
`session.json` includes recorder drop/error counts; `ingress.jsonl` preserves raw
bytes, receipt timing and connection/command events. Disk use grows with duration.

**Export results** on real telemetry copies a complete flushed prefix without
stopping capture. The export contains:

- `raw_session/`: replayable ingress snapshot and metadata;
- `telemetry.csv`: every received T1/T2 field, including raw ADC/DAC counts,
  applied DIR/SWEN, learned map, PI, faults, freshness and queue counters;
- `measurements.csv`: derived engineering values plus reported T2 extensions;
- `export_info.json`: sample count, sequence gaps, decode errors and provenance.

T1 exports leave unavailable T2 columns blank. Logging preserves everything that
arrives; it cannot reconstruct samples lost on the board or transport. Raw ADC
columns are telemetry snapshots, not a 50 kHz stream. The MCU learner integrates
many ISR samples per observation, so T2 alone cannot replay the fit exactly.
The local simulator manifest is not the connected board's firmware identity.

Live plots start **paused**. Use **Refresh visible plots**, or enable **Live plots
(2 Hz)**. Numeric status and recording continue independently. Hidden plots skip
redraws; live Lab/Board calibration display buffers hold up to 6,000 samples and
the Lab plots use the most recent 60 seconds. Full recordings and completed
simulation exports retain their full data. Simulation still draws results only
after calculation finishes.

See [live capture and rendering checks](docs/LIVE_CAPTURE_CHECKS.md) for the
physical USB recording check, rendering measurements and regression coverage.
