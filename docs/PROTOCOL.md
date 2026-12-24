> Superseded for the local-only T4/D2 candidate: see [LOCAL_ONLY_IDENTIFIER.md](LOCAL_ONLY_IDENTIFIER.md). The T3 material below documents the previous combined candidate.

# SCV2 dashboard protocol

## Read-only evidence record D1

The firmware-owned [D1 schema](../../scv2/docs/READONLY_TELEMETRY.md) supplements
T2 with 21 values at approximately 1 Hz: build/UID/reset identity, evidence counts,
weighted means/spreads, gain eligibility, last-attempt uncertainty/residual/weight
and configured learning thresholds. The parser is `src/readonly_diagnostics.py`.
T1 and T2 field contracts are unchanged. D1 is accepted raw or inside W1, shown
on Board calibration, and retained in `ingress.jsonl`; the T1/T2 CSV exports do
not add D1 columns. D1 never counts toward sample Hz or refreshes HUD measurement
freshness. Eligibility is not a settled/accurate flag. Old firmware without D1
continues to show its T2 map, with evidence marked unavailable.

The SCV2 firmware remains authoritative for the bytes it emits. This document
records the contract implemented by this dashboard so compatibility changes can
be coordinated between repositories.

## Ownership boundary

- The [SCV2 firmware repository](https://github.com/weiliangng/scv2) owns the
  emitted `T1` schema and semantics, telemetry cadence, USB CLI commands, and
  physical USART1 interface.
- The ESP Serial Bridge repository owns UART capture, wireless envelopes,
  buffering, batching, and network configuration.
- This repository owns record validation and buffering, dashboard calculations
  and presentation, USB CLI transaction handling, desktop setup, packaging,
  and dashboard releases.

Firmware- and bridge-controlled values below are recorded as compatibility
requirements, not redefined by this repository.

## T1 telemetry

The input is an ASCII, newline-delimited CSV record beginning with `T1`,
followed by exactly 69 positional base-10 integers. Firmware normally terminates
records with CRLF and emits approximately one record every 10 ms. The dashboard
tolerates missing records but rejects incomplete records, non-integer values,
and legacy 68-field records. Unrelated CLI output is ignored.

The fields after `T1`, in order, are:

```text
seq, adc_hz, usb_drop, dma_last, dma_max,
adc_vcap, adc_vbus, adc_iload, adc_iop, adc_ion,
vc_mV, vb_mV, il_mA, iop_mA, ion_mA, io_mA, ic_mA, pset_W,
btn_in, dir_out, swen_out, mode_out, rvsoff_out, nsil_out, led_out,
dac1_ch1, dac1_ch2, dac3_ch1, dac3_ch2,
mode_req, decision, swen_req, safe, uvlo, fault_latched, fault_bits,
fault_healthy_ms, can_bus, can_p, can_p_valid, can_p_fresh,
can_e, can_e_valid, can_e_fresh, can_e_disabled,
can_swen, can_swen_valid, can_swen_fresh,
uart_p, uart_p_valid, uart_p_fresh, uart_e, uart_e_valid, uart_e_fresh,
uart_swen_req, man_p, man_p_valid, man_swen, man_swen_valid,
btn_swen, btn_swen_valid, cap_energy_mJ, vcap_max_mV,
cap_unhealthy, cap_bad_windows, cap_derates, cap_dE_mJ_min,
cap_dV_mV_min, can_tx_enqueue_fail
```

The decoder and display units are defined alongside `FIELDS` in
`src/scv2_dashboard.py`. An incompatible future format should use a new record
prefix; T2 below is the current extension and does not change T1.

## T2 telemetry

Current firmware emits `T2` with exactly **93 integers**: all 69 T1 fields above
in unchanged order and units, followed by these 24 fields:

```text
algo, feedback, held_budget_mW, pi_trim_mW, pi_z_mW, learn_flags, map_ver, checkpoint_gen, gain_p_ppm, offset_p_uA, gain_n_ppm, offset_n_uA, a_p_mcount, b_p_mcount, a_n_mcount, b_n_mcount, windows_p, windows_n, learn_accept, learn_reject, sigma_mJ, can_link, cmd_age_ms, controller_ms
```

`algo`: legacy=0, PI=1, adaptive=2. `feedback`: link/source unavailable=0,
fresh=1, startup default=2, healthy-link packet holdover=3, energy sentinel=4,
explicit disable=5. `can_bus` remains RX activity; `can_link` separately reports
recent RX or successful ACKed TX without bus-off. `cmd_age_ms=4294967295` means
no CAN command since boot. `controller_ms` is board time, modulo uint32.

`held_budget_mW` is the untrimmed received/default budget. Holdover setpoint is
that budget minus 5000 mW; startup uses 50000 mW. PI trim/integral are mW,
gains are ratio times 1e6, offsets are A times 1e6, A/B coefficients are DAC
counts and counts/A times 1000, and uncertainty is mJ. Coefficient fields report
the map coherently published to the fast ISR. Integers are truncated when scaled.

`learn_flags` bits: 0 observation collection armed, 1 dirty/unsaved evidence,
2 checkpoint restored at boot, 3 save queued, 4 map/seed request pending,
5 save failed, 6 continuous PI active, 7 burst policy active. Map version counts
RAM publications; checkpoint generation counts successful saves and survives
reboots. They are different counters.

The Board calibration tab displays reported data, including persistence state.
T1 sources remain supported and show calibration as not reported. Raw sessions
preserve the full record; measurement CSV adds `reported_<field>` T2 columns
in these wire units. Graphs/HUD show the reported untrimmed input budget and keep the reported
`pset_W` separate. The desktop applies no holdover/PI/burst adjustment;
unavailable energy stays blank. Learning is executed on the STM32; the desktop displays its reported state.

Wireless W1 envelopes can contain either T1 or T2; the envelope and capture-time
semantics are unchanged. Update an ESP bridge whose input filter only accepts
T1 to forward T2. The companion ESP source now accepts both.

## Timestamped wireless TCP (`W1`)

The new bridge listens on `192.168.4.1:8881` (UART1) and supports one dashboard
client. It batches complete records every 100 ms. TCP is a byte stream: one
receive may contain part of a line, several lines, or portions of several
batches. LF delimits records, never TCP write/receive boundaries.

```text
W1,<boot_id>,<capture_us>,<prepared_us>,<bridge_drops>,T1,<69 unchanged integers>\n
```

All envelope numbers are unsigned decimal. `boot_id` is a 32-bit random ESP
boot identifier; `capture_us` and `prepared_us` are 64-bit monotonic ESP timer
values. `capture_us` records completion of a UART line in the UART receive
callback. `prepared_us` records assembly into the outgoing batch, **not** TCP
acknowledgment or PC delivery. `bridge_drops` is a wrapping 32-bit cumulative
counter of queue/oversize/age drops and UART error events. A UART error can
lose multiple records, so this is diagnostic, not an exact loss total. Data
discarded on client attach or abandoning a connection is not counted there;
`T1.seq` gaps are the end-to-end indicator when sequence continuity exists.

The nested `T1` record has exactly the existing schema. Only TCP requires `W1`;
USB, direct serial and legacy UDP still use unwrapped `T1`.

The dashboard subtracts the first capture timestamp using integer arithmetic,
then converts microseconds to seconds. Graph spacing and **ESP: … Hz** depend
only on received ESP timestamps, including real jitter and missing samples.
It does not force `seq * 10 ms`, spread records across PC arrival intervals, or
map ESP time onto the PC clock. The rate is received-record intervals divided
by their capture-time span over approximately the most recent ESP second; it
is not the network packet rate. Missing records reduce that rate.

Automatic TCP reconnect resets the byte parser but preserves the timeline for
the same ESP boot. A changed boot ID resets graph history, rate history, and
HUD averaging. A backwards timestamp within one boot is rejected. A controller
sequence reset clears HUD averaging without resetting the ESP clock; normal
32-bit sequence wrap is handled as wrap. Manual Connect starts a new session.

The ESP's 8 KiB UART RX buffer and UART callback isolate capture from network
backpressure. A 64-record queue drops oldest data when full; records older than
500 ms are discarded before batching. An application batch that cannot be
fully submitted to the socket within 500 ms closes the connection. These are
application buffer limits, **not** a maximum end-to-end latency guarantee:
TCP can still delay bytes already accepted by its own buffers. Reconnect does
not replay unacknowledged data from a previous connection.

PC monotonic time is used only for receipt/connection watchdogs in TCP mode.
The HUD reports receiving or stale/holding; absolute delivery age is unknown
without synchronizing clocks. `prepared_us - capture_us` is only ESP queue
age. Capture timestamps include UART transmission and callback scheduling;
exact MCU acquisition time would require an MCU timestamp in a future schema.

## USB CLI transaction

USB CDC is the only command-capable transport. The dashboard writes commands
with CRLF, recognizes the exact prompt `scv2> ` as command completion, and uses
a five-second prompt timeout. When it enabled the USB telemetry mirror, one
dashboard command is executed as:

```text
telemetry off -> wait for prompt -> requested command -> wait for prompt -> telemetry on
```

The dashboard does not locally restrict firmware commands. Commands including
`ctrl direct`, `gpio`, `dac`, and `cal` can affect physical hardware.

## Transport values

CAN status uses firmware-reported `can_link`, command validity/freshness flags,
and `feedback` when CAN is selected. The firmware currently uses 200 ms for
RX/ACK link evidence and 300 ms for command freshness; the dashboard does not
duplicate these thresholds or infer loss from `cmd_age_ms`. Healthy CAN and
usable power/energy feedback are separate: startup, held budget, energy sentinel
and explicit disable receive distinct labels. Legacy T1 exposes RX activity
only, not ACK-based link health. The PC `--packet-timeout` is independently a
USB/Wi-Fi telemetry watchdog; expired telemetry makes CAN state unknown.

- USB CDC: conventional host setting 115200 baud, bidirectional.
- SCV2 USART1: 921600 baud, 8-N-1, always-on telemetry, receive-only client.
- ESP Serial Bridge UART1: 921600 baud, timestamped TCP port 8881, 100 ms batches.
- Legacy ESP Serial Bridge firmware: raw UDP port 14551.
- TCP receiver: connects to the selected bridge host and port, sends no UART
  commands, retries after 500 ms, and reconnects after the packet timeout
  (default 3 seconds) without received bytes.
- UDP receiver: binds all local interfaces, performs no discovery, and sends no
  reply.

The original firmware contract is maintained in the
[SCV2 firmware repository](https://github.com/weiliangng/scv2).

## Full telemetry capture and export

Connecting starts an ingress session before the receiver starts. Capture is
upstream of display coalescing and remains active when plots are paused. No
T1/T2 wire fields have changed for this logging update. `telemetry.csv` exports
all 93 supported T2 fields in wire units (and sample/receipt time and epoch),
leaving the extension blank for T1. The derived `measurements.csv` remains
available. Raw ingress includes W1 envelopes and non-telemetry CLI output.

Export copies a flushed record boundary and decodes it as a stream while the
original recording continues. Snapshot metadata includes recorder drops/errors;
export metadata adds sequence gaps and decode errors. Live plot history limits
do not truncate an active session export. If explicit recording was stopped,
export uses that saved recording; only the unrecorded fallback is bounded.

Raw ADC/DAC fields are snapshots at the telemetry rate, not the complete ISR
observation stream. T2 does not expose all cumulative regressors, acceptance
weights or timing assumptions needed to reproduce each MCU learning update.
`session.json` records capture metadata and recorder errors/drops. Board identity
is retained in raw D1/D2 records when emitted; T1/T2 alone do not report it.

## Runtime PI switch

`learn pi on|off` queues a control-task-owned transition; `learn pi` reports
the applied state. Default is on after reset; the setting is not persisted.
Off suppresses proportional/integral correction and PI calibration compensation;
learning and feedforward remain independent. Existing burst control, safety gates
and the fixed missing-feedback budget reduction remain unchanged.
Transitions clear trim/integral. Re-enable starts with zero integral.
T2 field order and rates are unchanged. `learn_flags` bit 8 advertises switch
support; bit 9 reports applied PI enabled state. Bit 6 still means currently
active, and is clear when disabled. Older firmware lacks bit 8; dashboard
control is unavailable. The dashboard waits for telemetry to show applied state.


## T3 and L1 local candidate

T1 and T2 remain unchanged and accepted by the dashboard. New firmware emits
T3 with the same 93 integer positions as T2, but gain/offset fields now mean
measured capacitor power -> effective bus power. learn_flags bit 10 identifies
this model. The A/B fields mean static fallback calibration. Other fields and
units retain their meanings. T3 is normally about 98 Hz: two 10 ms telemetry
slots per second carry local diagnostics instead. Those slots do not increment
the measurement sequence, so they do not masquerade as transport loss.

L1 snapshots alternate legs every 500 ms (one per leg per second). Each frame
has exactly 50 integers after L1, in this order:

```
controller_ms, direction, status, locked, wall_mask, p1_samples, p2_samples, lock_fail, r1_ppm, r2_ppm, sigma_uA, bias_uA, huber_rate_ppm, solve_rejects, collapse_rejects, r_min_ppm, envelope_count, relock_active, relock_done, relock_count, dac_std_mcount, n_eff_milli, fit_rmse_uA, dbic1_milli, dbic2_milli, r_lock_lo_ppm, r_lock_hi_ppm, y_pred_uA, innovation_uA, huber_weight_ppm, slope_ratio_ppm, dac_ff_mcount, ff_trim_mcount, ff_used, work_max_cycles, missed_ticks, sample_ms, gate_guard, gate_swen, gate_slew, gate_rail, gate_current, gate_cv, theta0_u, theta1_u, theta2_u, theta3_u, theta4_u, theta5_u, theta6_u
```

_ppm values are times 1e6; currents _uA times 1e6 A; DAC values _mcount times
1000 counts; _milli times 1000. theta*_u are coefficient values times 1e6, with
the v5 feature-dependent units. INT32_MIN denotes unavailable/nonfinite data.
Gate counters, FF/trim, missed ticks, sample_ms and maximum cycles describe
the active/global converter service even when the other leg's model is shown.
ff_used means the fast path selected learned feedforward, not proof of SWEN on.
p2_samples includes the original port's initial-lock/import acceptance baseline;
look at increments. Scratchpad p1_samples/dac_std reset when the lock releases
scratch memory; zero after lock does not imply a failed excitation test.

Diagnostics never count as measurement Hz or keep HUD measurements fresh.
L1 is retained in raw ingress recordings; T3 CSV exports explicitly include
power_model_revision. The dashboard's LT8708 debug tab shows all fields and
residual/noise/outlier histories. T1/T2 sources still work, with no invented L1.
Setup's published bundle is unchanged;
use the matching local candidate images, not the published bundle, for this port.

Wi-Fi requires the accompanying ESP bridge prefix-whitelist update (T3/L1).
It changes no pins, radio policy or network command ownership. Bridge host tests
still verify that network input cannot become a UART control command.

## Direct board-state presentation

See [all reported CAN/UART states](REPORTED_INPUT_STATES.md) for decision and
feedback mappings, raw flag semantics, output/request separation, and exhaustive
permutation checks. The dashboard consumes reported decisions instead of
re-running arbitration or reconstructing setpoints.
