# Dashboard setup, operation, and troubleshooting

The **Setup** tab implements the guided cross-repository bring-up workflow.
The [design and delivery status](BRING_UP_SETUP_PLAN.md) records its remaining
hardware qualification and diagnostic limitations.

## Guided bring-up

1. **Prepare:** for programming, download/verify an intentionally matched firmware
   pair. The bundled manifest still pins the older bringup-2026-12-09 T2/D1 pair,
   not the current T4/D2/L1 pair. It pins exact bytes by immutable GitHub commit
   URLs and SHA-256. Check installed
   CubeProgrammer and esptool; browse to tools if discovery misses them. ST's
   installer handles its own license/driver steps. The optional esptool action
   downloads the pinned official standalone 4.11.0 Windows archive, verifies it,
   and retains its complete archive contents. No separate Python is required.
2. **Program:** disconnect using the shared toolbar; confirm DC bus off near the
   action. Inspect/back up the selected target, review its identity and option
   differences, then confirm bus off again and Program. STM32 persistent pages
   are backed up before writing; only application pages and the three reviewed
   boot bits are touched. ESP full-image programming needs an explicit NVS
   replacement acknowledgement. No mass erase, read-unprotect or eFuse operation.
3. **Connect:** use the existing toolbar (USB serial, or Wi-Fi TCP
   `192.168.4.1:8881`). Optional Wi-Fi switching asks first, remembers the current
   user profile and provides **Restore previous Wi-Fi**. Download needed files
   before leaving Internet Wi-Fi if you plan to program later; viewing an
   already-programmed bridge requires no download. Manual connection works when Windows denies location
   access or uses localized netsh output. **Check bridge status** is a snapshot;
   repeat it when it ages. Pairing explicitly records bridge ID → STM32 UID.
4. **Check board:** open the shared **HUD** board instruments. The image is the
   supplied **top view**. Hover/click a gauge, connector or status light for
   details; keyboard arrows + Enter also work. Fresh UART power+energy still has priority
   over CAN; Setup displays the firmware's decision. CAN link evidence without
   power/energy packets is amber. Missing telemetry makes measured ports grey.
5. **Calibrate:** the calibration page lives here and shares the main connection.
   Current T4 firmware shows PI/local identifier and checkpoint state; historical
   referee-map import/export is disabled. Reset/checkpoint commands require USB
   and the firmware's eligibility conditions. Historical T2 firmware retains its
   four-parameter map/evidence display and host stability heuristic. Neither
   stability nor idle parameters certify accuracy. Review a separate load run
   and export the report with complete raw ingress.

Tool preferences, downloads, programmer backups and pairing records live under
`%LOCALAPPDATA%\SCV2`; raw live sessions retain the existing `sessions` location
beside the dashboard. Programmer transcripts and failures are retained even
when a transaction fails. Wi-Fi restoration data survives an app crash; the
next launch offers restoration. On close you can return to Connect to restore,
or explicitly keep the current network and retain the recovery record.

Only one live transport is open, so USB/Wi-Fi do not double-count observations.
Firmware cumulative counts are not individual regression records. Diagnostics are
logged in full, but the firmware does not yet emit accepted-window regressors;
the report explicitly records that limitation. It does not reconstruct missing
observations. Idle time and flat parameters without gain eligibility never
produce a completion claim. Live graphs start enabled and redraw at 5 Hz;
recording continues independently of redraws.

The following historical bringup-2026-12-09 validation used the older firmware
pair; it is not qualification of new images. The Setup controls were exercised with fake programmers and real verified
images; public downloads, official helper provisioning and tool version checks
also pass. A real, already-programmed STM32 completed inspect/backup/program/
verify/reconnect through Setup with the same UID, boot settings, all four map
values and 440 accepted observations retained. The download command resets
before debugger detach; the repeated trial added no crash-journal entry.
See [hardware validation notes](SETUP_VALIDATION_2026-12-09.md). Factory-blank
bring-up and powered robot/radio qualification remain separate checks. ESP
inspection/full-image programming/verification also passed through Setup after
a USB power-cycle, with its expected build and AP name confirmed over USB.
The actual Setup Wi-Fi join/status/pairing/TCP/logging/restore sequence also
passed at 100 Hz with zero sequence gaps or recording drops; the primary
Internet network was restored automatically.

This guide covers the desktop application owned by this repository. The
[SCV2 firmware repository](https://github.com/weiliangng/scv2) remains
authoritative for the `T1` field semantics, USB CLI commands, telemetry timing,
and physical USART1 interface. See [PROTOCOL.md](PROTOCOL.md) for the contract
the dashboard currently implements.

Before connecting hardware, a human must confirm the actual pin-to-signal
wiring, logic voltage, and common ground. Do not infer wiring from this guide.

## Run the released application

Download `SCV2-Dashboard.exe` and `SCV2-Dashboard.exe.sha256` from the
[latest release](https://github.com/weiliangng/scv2-dashboard/releases/latest).
The executable runs on 64-bit Windows 10 or 11 without a separate Python, Qt,
or CMake installation. It is unsigned, so follow the organisation-approved
Windows SmartScreen review process.

Keep the checksum beside the executable. To inspect both values in PowerShell:

```powershell
Get-FileHash -LiteralPath .\SCV2-Dashboard.exe -Algorithm SHA256
Get-Content -LiteralPath .\SCV2-Dashboard.exe.sha256
```

The two SHA-256 values must match. Different builds of the same source are not
guaranteed to have identical hashes; compare against the checksum published
with the specific executable being used.

Only one application can normally own a COM port. Close other dashboard
instances, serial terminals, and IDE serial monitors before connecting.

## Run from source

The pinned development environment is tested with 64-bit Python 3.14. From the
repository root, install `uv` and run:

```powershell
uv venv --python 3.14 .venv
uv pip install --python .\.venv\Scripts\python.exe -r .\requirements-build.txt
.\.venv\Scripts\python.exe .\src\scv2_dashboard.py --self-test
.\.venv\Scripts\python.exe .\src\scv2_dashboard.py --demo
```

A conventional Python installation also works:

```powershell
py -V:3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements-build.txt
```

There is no need to activate the environment. The direct Python command always
runs the source. `Start SCV2 Dashboard.cmd` runs the root executable first when
one exists and falls back to the source environment only when it does not.

Useful source options include:

```text
--port COM8
--baud 115200
--transport serial|tcp
--tcp-host 192.168.4.1
--tcp-port 8881
--packet-timeout 3.0
--demo
--exit-after SECONDS
--self-test
```

Options preselect controls but do not press **Connect** automatically.

## Connect a telemetry source

The values below describe the contract currently consumed by the dashboard;
confirm firmware-controlled interface details in
[PROTOCOL.md](PROTOCOL.md) and the SCV2 firmware documentation.

### Board USB CDC

1. Select **USB serial** and refresh the port list.
2. Select the SCV2 COM port. The displayed 115200 baud is a host convention;
   USB CDC does not use it as a physical baud rate.
3. Leave **Enable USB telemetry while connected** selected.
4. Select **Connect**.

The application requests `telemetry on` after connecting and `telemetry off`
before disconnecting.

### External serial receiver

1. Connect a receive-only adapter using the firmware-approved wiring.
2. Select **USB serial**, the adapter COM port, and `921600` baud.
3. Clear **Enable USB telemetry while connected** because this transport cannot
   accept USB CLI commands.
4. Select **Connect**.

The dashboard must not be used to infer the MCU pin, signal voltage, or ground
connection. Those are hardware/firmware-owned facts.

### Calibration over USB

Open **Setup → 5 Calibrate** over the board's USB COM connection. Current T4
firmware exposes local identifier reset/checkpoint operations; historical
referee-map file import/export is disabled. Reset requires UVLO and SWEN off;
saving is queued and subject to firmware eligibility checks. Verify checkpoint
completion rather than treating a queued response as a durable save. See the
[firmware/version notes](../README.md#technical-tools-and-firmware-versions)
and [consistency review](SCV2_CONSISTENCY_REVIEW.md).

### ESP Serial Bridge TCP (100 ms batches)

1. Use a bridge already programmed with the SCV2 timestamped TCP firmware.
   Join **SCV2-Bridge-XXXXXX** in Windows Wi-Fi settings (default password
   **33013401**, unless changed), or use **Setup → 3 Connect** to list/select
   the adapter, enter the exact SSID/password and connect to bridge Wi-Fi.
   No firmware download is required just to join an already-programmed bridge.
2. Select **Wi-Fi TCP (100 ms)**, host `192.168.4.1`, port `8881` (or the
   configured bridge endpoint).
3. Select **Connect**. The dashboard automatically reconnects after a dropped
   connection or the receive timeout. Only one TCP viewer is supported.
4. Disconnect telemetry before changing networks. If you used the Setup helper,
   choose **Restore previous Wi-Fi** there; otherwise rejoin through Windows.

See [bridge connection methods and checks](BRIDGE_CONNECTION.md) for the ESP
source defaults, USB SSID discovery, read-only HTTP status and custom station mode.

Graphs use only ESP capture timestamps, retaining all roughly 10 ms samples
inside each 100 ms batch. The HUD and cards refresh with the latest batch.
**ESP: … Hz** shows received sample cadence in ESP time; its tooltip reports
ESP queue age and drops/errors. The **gaps** indicator uses `T1.seq`.

**Receiving** confirms arriving telemetry, not its absolute age. PC time only
drives watchdogs. Wireless remains receive-only; USB CLI stays on USB.

## USB CLI tab

The USB CLI tab is enabled only for a board USB CDC connection when automatic
USB telemetry is selected. For each command, the application pauses its own
telemetry mirror, waits for the `scv2> ` prompt, sends one command, waits for
the next prompt, and restores telemetry. It uses a five-second prompt timeout.

The dashboard does not restrict firmware commands. Commands such as `ctrl`,
`gpio`, `dac`, and `cal` can change hardware state. Consult the firmware's
[CLI guide](https://github.com/weiliangng/scv2/blob/main/CLI_GUIDE.md) and use a
safe, current-limited bench setup.

## Build the Windows executable

Install `requirements-build.txt`, close any running copy of the root
executable, and run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-dashboard-exe.ps1
```

The script creates `SCV2-Dashboard.exe` in the repository root and waits for
its packaged self-test. PyInstaller output and executables are ignored by Git.
Build on 64-bit Windows for 64-bit Windows targets; PyInstaller does not
cross-compile the Windows application.

## Publish a dashboard release

Dashboard releases are independent of SCV2 firmware releases. After committing
and pushing a tested dashboard change, push a version tag such as `v1.2.0`:

```powershell
git tag -a v1.2.0 -m "SCV2 Dashboard v1.2.0"
git push origin v1.2.0
```

The release workflow tests and packages the dashboard on a clean Windows
runner, publishes `SCV2-Dashboard.exe`, and publishes its matching checksum.

## Troubleshooting

### Python, environment, or imports are missing

- Run commands from the repository root.
- Confirm `.\.venv\Scripts\python.exe --version` reports Python 3.14.
- Recreate `.venv` and reinstall `requirements-build.txt` if imports such as
  `PySide6`, `numpy`, `pyqtgraph`, or `serial` fail.
- Do not substitute an unrelated global `pip` executable.

### COM port is missing or access is denied

- Confirm the cable supports data and inspect Windows Device Manager.
- Close every other program that might own the port.
- Reconnect the device and select **Refresh ports**.

### Packets arrive but no values appear

- Confirm the firmware emits the exact 69-field `T1` schema in
  [PROTOCOL.md](PROTOCOL.md); legacy 68-field records are rejected.
- Use the connection message to inspect malformed-record errors.
- For USB CDC, enable automatic USB telemetry.
- For a receive-only serial stream, disable automatic USB telemetry.

### USB gets delayed or gaps increase over time

The serial reader drains available bytes in chunks and reassembles complete
lines independently of UI updates. It retains at most 250 ms / 64 KiB of
complete lines for the display. During a UI stall, older lines are discarded
and counted instead of blocking serial reads or replaying a long backlog.
This bounds application buffering; it does not bound USB or driver latency.

- **UI: … ms** measures Python receipt to UI processing for the latest line.
  It excludes time spent on the board, USB bus, and in the driver.
- **Host discarded** counts complete lines discarded from the display buffer.
  A rising count indicates the UI is falling behind. Graphs and HUD averages
  omit these lines; the dashboard is a live viewer, not a lossless recorder.
- Hover over the data rate to see the driver's queued input bytes and session
  peak. Brief queues of one or several records are normal. A sustained growing
  queue means Python is not draining the driver fast enough.
- **USB drops** is the firmware's cumulative telemetry-output drop counter.
  Watch its change, rather than interpreting a historical nonzero value as a
  current failure. Host backpressure can also cause firmware drops.
- **gaps** counts missing T1 sequence numbers. These can include host discards,
  firmware loss, and deliberate telemetry pauses for CLI commands.

To compare receive strategies without rendering the dashboard, disconnect it
and run this from the repository root while the USB-connected board stays on:

```powershell
.\.venv\Scripts\python.exe .\scripts\probe-serial.py --port COM4 --seconds 8 --output usb-probe.json
```

The probe alternates `readline()` and chunk reads twice, prints the receive
rate, sequence gaps, firmware-drop counters, queued bytes, CPU time, and
delivery intervals, then disables its USB telemetry mirror. It sends only
`telemetry on/off`. Use the actual board COM port; this probe is for USB CDC,
not a receive-only UART adapter. With un-timestamped T1, neither the probe nor
the UI can measure absolute acquisition-to-display latency.

If the direct probe is healthy while the UI lags, focus on the dashboard and
PC load. If both stall, compare dashboard reconnect, USB reconnect, and board
reset separately before restarting Windows. Record which action restores the
stream, any driver errors, and the counter changes. A Windows restart alone
does not isolate the driver because it also restarts Python and the USB session.

### TCP reconnects or reports that W1 firmware is required

- Confirm the ESP runs the new timestamped firmware and the dashboard host/port
  matches it. Raw TCP from the original transparent bridge is not `W1`.
- Close any other TCP viewer; the bridge accepts one at a time.
- Confirm the PC is on the ESP access point and check the firewall profile.
- **ESP: 100 Hz** describes the captured samples, not 100 UI updates per second.
  Batching normally updates the cards 10 times per second.
- If gaps increase, inspect the bridge drop/error tooltip. TCP cannot recover
  UART losses, queue overflows, or discarded data across a reconnect.

### Install dependencies offline

On an internet-connected Windows PC using the same Python version and CPU
architecture, download the pinned wheels:

```powershell
py -V:3.14 -m pip download -r .\requirements-build.txt -d .\dashboard-wheels
```

Copy `dashboard-wheels`, create `.venv` on the offline PC, and install only
from that directory:

```powershell
.\.venv\Scripts\python.exe -m pip install --no-index --find-links .\dashboard-wheels -r .\requirements-build.txt
```
