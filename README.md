# SCV2 Dashboard

Windows dashboard for viewing and recording SCV2 supercapacitor-controller
telemetry over USB serial or the ESP32 wireless bridge. Start with **HUD**,
**Graphs**, and **Readouts**. Setup, USB CLI and LT8708 debug are technical tools.

## Run and connect

1. Download **SCV2-Dashboard.exe** and its checksum from the
   [latest release](https://github.com/weiliangng/scv2-dashboard/releases/latest).
   The single Windows x64 executable includes its Python/Qt dependencies.
2. Verify the download in PowerShell and compare the result with the release's
   `SCV2-Dashboard.exe.sha256` or `SHA256SUMS.txt`:

   ```powershell
   Get-FileHash .\SCV2-Dashboard.exe -Algorithm SHA256
   ```

3. Run the executable. Choose **USB serial**, select the SCV2 COM port, leave
   **Enable USB telemetry while connected** checked, and click **Connect**.
   The normal USB setting is 115200; this is a host convention for USB CDC.
   Only one program can own a COM port, so close other serial terminals first.
4. Check the three pages below. Connecting starts raw recording automatically in
   `sessions/` beside the executable. Numeric readouts and recording continue
   even when you disable live plot redraws.

### Connect through the ESP32 bridge

The current ESP firmware creates **SCV2-Bridge-XXXXXX**, with default password
**33013401**. Its telemetry endpoint is **192.168.4.1:8881**. Use the configured
password if changed; the ESP USB boot log at 115200 baud prints its actual SSID.

- **Windows method:** join that network in Windows Wi-Fi settings. In the
  dashboard, select **Wi-Fi TCP (100 ms)**, host **192.168.4.1**, port **8881**,
  and click **Connect**. Disconnect and rejoin your normal network when finished.
- **Setup method:** while disconnected, open **Setup → 3 Connect**, list/select
  the Wi-Fi adapter, enter the exact SSID/password, and click **Connect to bridge
  Wi-Fi…**. Check bridge status, then connect TCP with the shared toolbar above.
  Disconnect telemetry before choosing **Restore previous Wi-Fi** in Setup.
  Joining an already-programmed bridge requires no firmware download.

Download needed files before changing Wi-Fi, since Internet access may pause.
Only one TCP viewer can connect. Wireless viewing is receive-only; firmware
commands and calibration operations require SCV2 USB. Use an ESP image that
forwards T4/D2/L1 for the current board firmware. See the
[bridge connection guide](docs/BRIDGE_CONNECTION.md) for status checks,
troubleshooting, custom station-mode builds and ESP source references.

For a receive-only USB-to-UART adapter on the debug USART1 stream, use the serial
source at **921600 baud, 8-N-1** and uncheck automatic USB telemetry. This debug
stream is separate from the command UART whose status appears in the HUD.
Confirm the physical wiring, logic voltage and common ground for your hardware.

## HUD

![HUD — actual dashboard rendering recorded T4 telemetry](docs/images/hud-trace-playback.png)

**HUD — recorded telemetry playback.** Use this page to check capacitor/bus
voltage, load, measured converter current, selected source, and protection state.
Hover or click instruments for the reported fields behind each indication.

- The yellow bar is a **voltage-derived estimate** of capacitor-bank energy using
  the configured nominal 5 F model and voltage window. It is different from the
  referee's virtual buffer energy and the firmware's integrated energy readout.
- The power beside **CAN/UART** is the board's **reported untrimmed budget**.
  Source selection and feedback labels come directly from `decision` and
  `feedback`; the desktop does not choose another source from fresh input flags.
- The smaller current bar uses measured `io_mA`; the power overlay compares the
  reported budget with calculated chassis load. The HUD averages 20 analogue
  samples; flags and source state remain immediate.
- **SWEN OUTPUT** means the MCU's enable output is asserted. It does not prove
  that the converter is physically switching or transferring power. Grey input
  indicators can mean unselected, unknown or stale: hover for the exact state.

In these captures, the CAN/UART budget is **50 W**, while Readouts shows a
**45 W** control-task setpoint. Both values were recorded from the board; they
are not required to match. See [reported input states](docs/REPORTED_INPUT_STATES.md)
and [HUD quantities](docs/HUD.md) for the definitions.

## Graphs

![Graphs — 29 seconds of recorded SCV2 telemetry](docs/images/graphs-trace-playback.png)

**Graphs — the same recorded interval.** The four panels show selected-source
virtual buffer energy, capacitor voltage, chassis load with reported budget,
and capacitor power with requested converter power.

The graph is a **30-second sweep** that clears at the next pass. **Live plots
(5 Hz)** starts enabled; **Refresh visible plots** redraws a paused view.
The 5 Hz limit is a display redraw rate, not the telemetry capture rate.
All incoming bytes are recorded before display coalescing.

`P_Chassis = Vbus × Iload`, `P_Cap = Vcap × Iout`, and
`P_Req = pset_W − P_Chassis`. These are calculated from telemetry snapshots,
not independent power-meter measurements. Unusable selected energy is left as
an unavailable interval rather than converted to zero. Serial plots use host
receipt timing; timestamped wireless plots use ESP capture timing and retain
actual gaps/jitter. Absolute wireless delivery age is unknown without clock sync.

## Readouts

![Readouts — recorded measurements, ADC/DAC counts, requests and flags](docs/images/readouts-trace-playback.png)

**Readouts — the same final recorded sample.** This page separates calibrated
measurements, raw ADC/DAC counts, command values, telemetry counters, physical
I/O, and control/safety flags. Scroll if your window does not fit all groups.

Read the units on each card: electrical values here commonly use **mV** and
**mA**, while HUD gauges use **V**, **A** and **W**. **Power setpoint** is the
reported `pset_W`, not the incoming CAN/UART budget. UART or manual values can
be INVALID while CAN is correctly selected. CAN RX activity, healthy-link
RX/ACK evidence, usable command feedback and SWEN output are separate facts.

## About these screenshots

These are captures of the **real Qt dashboard replaying saved device bytes**,
not built-in demo values or generated UI illustrations. All three use
`scv2-20261224-233845-918574`, recorded seconds **150–179**: **2,842 T4 samples**,
**58 L1 records**, **29 D2 records**, and **zero measurement sequence gaps**.
The recorded build tag is `127CEEC2`; that tag alone is not a Git commit identity.

The banner marks the offline documentation playback, so USB/Wi-Fi can correctly
show offline while recorded CAN and measurement values are displayed. Only the
absolute receipt clock was shifted to render a fresh replay frame; telemetry
values and relative receipt intervals were preserved. A
[provenance record](docs/images/trace-playback-provenance.json) contains the
source hash and exact interval. No raw session files are committed here.

The released dashboard has no simulator or session-playback page. To reproduce
these documentation captures with a closed recording available locally:

```powershell
.\.venv\Scripts\python.exe scripts/render-readme-traces.py `
  --session sessions/scv2-20261224-233845-918574 --start 150 --seconds 29
```

## Record and export

The recording bar is available on every page:

- **New recording…** selects a parent folder and starts a new session.
- **Stop recording** closes the current recording without disconnecting viewing.
- **Open recording folder** opens the saved session directory.
- **Export telemetry…** copies a flushed snapshot while recording can continue.

An export contains `telemetry.csv` (reported wire fields), `measurements.csv`
(derived values and reported extensions), `export_info.json`, and
`raw_session/` (ingress bytes, timestamps, events and recorder metadata).
Raw ingress retains T4 measurements, D2 identity, L1 diagnostics and CLI traffic.
CSV exports do not add every D2/L1 field as measurement columns. Missing historical
T2 columns are blank for T4; missing measurements are not reconstructed.

Watch recorder drop/error counts and sequence gaps. CLI telemetry pauses,
disconnects and actual transport loss can all create gaps. Raw ADC/DAC fields
are snapshots; the current board's nominal 25 kHz ISR does not stream every sample here.
A typical current-firmware trace has about **98 T4 measurements/s**: two slots
per second are used for L1 diagnostics, with no fake sequence-number loss.

## Technical tools and firmware versions

- **Setup** prepares tools, inspects/programs devices, checks connections and
  exposes calibration under **5 Calibrate**. Its bundled manifest is still the
  older **bringup-2026-12-09 T2/D1 pair**. It is not the current T4/D2/L1 image
  pair: check identities and use an intentionally matched firmware bundle.
- **USB CLI** sends firmware-owned commands over SCV2 USB. Commands such as
  `ctrl`, `gpio`, `dac` and `cal` can affect hardware. Wireless transport cannot
  send them. The dashboard pauses/restores its USB telemetry mirror around a
  command transaction.
- **LT8708 debug** displays reported local-identifier diagnostics. With current
  T4 firmware, **Setup → 5 Calibrate** shows PI and local checkpoint state;
  historical referee gain/offset files cannot be imported/exported. Local reset
  requires UVLO and SWEN off. Checkpoint saving is queued and guarded by the
  firmware; a queued response is not durable completion.

The desktop accepts T1/T2/T3/T4 measurements and D1/D2/L1 diagnostics, raw or in
supported W1 envelopes. Historical compatibility does not make old calibration
commands valid on new firmware. See the
[SCV2 local-only contract](https://github.com/weiliangng/scv2/blob/f6f05703e86ceca4f98c3bac7137c45aa5620fd6/docs/LOCAL_ONLY_IDENTIFIER.md),
[dashboard protocol](docs/PROTOCOL.md), and
[consistency review and remaining issues](docs/SCV2_CONSISTENCY_REVIEW.md).

## Source and build

Use Python **3.14 x64** on Windows. No sibling SCV2 repository, simulator,
Visual Studio or native C compiler is needed:

```powershell
uv venv --python 3.14 .venv
uv pip install --python .\.venv\Scripts\python.exe -r .\requirements-build.txt
.\.venv\Scripts\python.exe .\src\scv2_dashboard.py --self-test
& ".\Start SCV2 Dashboard.cmd"
```

To package the single executable and run its packaged self-test:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-dashboard-exe.ps1
```

CLI options such as `--port`, `--transport serial|tcp`, `--baud`,
`--tcp-host`, and `--tcp-port` preselect controls; click **Connect** to start.
`--demo` uses synthetic telemetry for testing, not the recorded data shown above.
See [detailed setup](docs/SETUP.md) and [capture checks](docs/LIVE_CAPTURE_CHECKS.md).
CI checks pushes/PRs; release tags can build an executable. Existing tested
release assets are preserved by CI. Keep executable, source ZIP, checksums and
release tag synchronized when updating a published release.
