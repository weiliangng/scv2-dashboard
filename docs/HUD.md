# HUD quantities and state

The HUD presents measured/reported telemetry with explicitly labelled desktop
calculations. It never selects a source or drives a controller. See
[reported input states](REPORTED_INPUT_STATES.md) for decision/phase mappings.

## Energy, power and current are different quantities

The yellow bar estimates usable physical capacitor energy from averaged voltage:
`0.5 × 5 F × (Vcap² − 5.26²)`, clamped to the nominal 5.26–26.3 V display
window (about 1660 J). This uses nominal capacitance, not a measured live fit.
The scale stays nominal when firmware derates `vcap_max_mV`; the runtime ceiling
is shown separately in Readouts and gauge details.

The virtual referee energy comes from the selected CAN/UART input and is normally
0–60 J. The Readouts integrated energy is the board's `cap_energy_mJ`, which uses
its own integration/rebasing policy. These three quantities can differ; they
are not interchangeable calibration references.

The HUD applies a 20-sample boxcar average to capacitor voltage, calculated
chassis load (`Vbus × Iload`) and measured `io_mA`. At about 98 measurements/s this
spans about 0.2 s. Flags, decisions and input budget are immediate. Readouts and
Graphs retain the corresponding unaveraged samples.

The power beside CAN/UART is the selected input's reported untrimmed
`held_budget_mW`. With legacy T1 it can show that selected input's valid/fresh
power field, but cannot invent a missing held value. The desktop does not
subtract holdover derating or apply PI/burst corrections. Readouts **Power
setpoint** is the independent reported `pset_W`.

The power overlay is reported budget minus averaged chassis load. It describes
budget headroom, not measured converter flow. Measured current is a separate bar;
positive current charges and negative current discharges the capacitor.
Firmware forces reported `io_mA` to zero with SWEN off because that monitor is
not considered valid while disabled. Zero reported current alone is not a
complete electrical diagnosis.

## Source and enable status

`decision` identifies the source/override the board selected. `feedback` supplies
the CAN policy label when CAN is selected. Input validity/freshness, `can_link`,
RX activity, `swen_req` and `swen_out` remain separate reported evidence.
The desktop does not rerun UART-before-CAN arbitration, infer link health from
age, or infer an internal gate from an output mismatch.

**SWEN OUTPUT** means the MCU enable output is asserted; it does not confirm a
converter switching waveform. PI, burst and protection lights use reported
flags. After a host telemetry outage the HUD marks measurements stale and input
state unknown, while local enumeration/bridge reachability may have independent
evidence. A stale host display does not prove a failed CAN cable.

## Relationship to CAN 0x077

The dashboard consumes debug text telemetry, not raw CAN frames. The
[firmware CAN protocol](https://github.com/weiliangng/scv2/blob/f6f05703e86ceca4f98c3bac7137c45aa5620fd6/CAN_PROTOCOL.md)
defines an 8-byte little-endian status frame: unsigned load power in 0.1 W,
unsigned capacitor voltage in 0.1 V, signed output current in 0.1 A, one reserved
byte, and status bits. The nominal 500 Hz CAN status cadence is distinct from
about 98 Hz T4 debug measurements and 5 Hz graph redraws.

CAN load uses the board's averaged `g_latest.p_chassis`, with unsigned clamping
and quantization. The dashboard's signed `Vbus × Iload` snapshot calculation
and HUD boxcar average are not a byte-exact reconstruction of that CAN field.
No direct CAN reception or power-meter accuracy is implied.
