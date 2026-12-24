# Board-reported CAN/UART states

Authority inspected: SCV2 commit `f6f05703e86ceca4f98c3bac7137c45aa5620fd6`.
Definitions are in `Core/Inc/scap_io_owner.h`, `Core/Src/scap_io_owner.c`,
`Core/Inc/scap_power_policy.h`, `Core/Src/scap_power_policy.c`,
`Core/Src/command_inputs.c`, and `Core/Src/can_protocol.c`.
The desktop has no build/runtime dependency on those files. It decodes the
reported fields rather than executing a second copy of the controller.

## Selected decision: every defined value

| `decision` | Display | Firmware context |
|---:|---|---|
| 0 | PROTECTION | Latched fault takes priority over source/mode selection |
| 1 | IDLE / UVLO | UVLO inhibits normal source/mode selection |
| 2 | NO SOURCE | External mode has neither selected UART input nor healthy CAN link |
| 3 | MANUAL | Manual power and manual/button enable arbitration |
| 4 | CAN | The board selected CAN packet policy |
| 5 | UART | The board selected the command UART |
| 6 | MEASURE | Requested measurement mode, or persistence override |
| 7 | DIRECT GPIO | Direct output control; normal converter algorithm is bypassed |
| missing/other | UNKNOWN | No supported decision reported |

`mode_req` is a request, not the selected decision. Fresh input flags do not
override protection, manual, measurement, direct mode, or the reported external
source. The UI does not correct apparently contradictory snapshots by choosing
another source.

## CAN packet policy: every defined feedback value

| `feedback` | CAN label when `decision=4` | Meaning reported by firmware |
|---:|---|---|
| 0 | SOURCE UNAVAILABLE | Feedback source unavailable |
| 1 | P/E FRESH | Fresh usable power/energy feedback |
| 2 | AWAITING COMMAND | Healthy-link startup policy before the first command |
| 3 | HOLDING BUDGET | Enabled command has gone stale; held-budget policy |
| 4 | ENERGY OFF | Fresh command intentionally disables energy feedback |
| 5 | COMMAND OFF | Command explicitly disables operation |
| absent (T1) | SELECTED | Selected CAN is reported; policy phase is not |
| other | STATE UNKNOWN | Unsupported phase |

The firmware's packet-policy precedence is link down, explicit disable, startup,
stale command, energy disable, then fresh feedback. An old disabled command
remains disabled: it must not be described as an enabled holdover command.
The desktop consumes the resulting phase and does not run these branches.

CAN's phase is not applied to an unselected CAN input. It shows STANDBY for a
reported healthy link, NO LINK for a reported unhealthy link, or RX ACTIVE /
NO RX for legacy telemetry without `can_link`. Legacy RX evidence cannot
establish ACK-based health. A reported selected CAN decision is preserved even
if the separately sampled `can_link` flag is false; the disagreement is visible
in its details, not repaired by desktop arbitration.

## UART and input flags

UART says SELECTED exactly when `decision=5`; otherwise it says NOT SELECTED.
All sixteen combinations of UART power-valid, power-fresh, energy-valid and
energy-fresh flags remain raw reported evidence. None causes desktop source
selection or fallback to CAN. CAN validity, freshness, energy-disable and enable
flags are likewise displayed verbatim in the input details.

The firmware normally selects UART only in external mode with both power and
energy fresh; otherwise healthy CAN is considered. That ordering is documented
here for interpretation, not implemented by the dashboard. CAN link evidence
uses RX/ACK and bus-off status; command acceptance, link activity and usable
energy are distinct. `cmd_age_ms=4294967295` means no command since boot.

Current firmware uses 200 ms for link evidence and 300 ms for command freshness.
The desktop does not compare ages against copies of those thresholds. Its
telemetry watchdog marks all input state UNKNOWN on a host transport outage.

## Budget, setpoint, energy and output

- `held_budget_mW` is displayed unchanged as the reported, untrimmed input budget
  while CAN/UART is selected, including the HUD power beside CAN/UART. For T1
  only, the selected input's reported valid,
  fresh power can be shown; an absent held budget is never fabricated.
- `pset_W` is displayed independently as the reported control-task setpoint.
  The desktop does not subtract 5 W, add PI trim, reproduce burst policy, or
  replace it with the latest CAN/UART/manual request. It is not measured power.
- Selected energy is shown only with that input's valid/fresh flags and usable
  feedback phase 1 when reported. The CAN energy-disable flag suppresses it.
  Inactive, held, startup, explicitly disabled or unknown feedback stays blank.
- `swen_req` is the upstream source enable request; `swen_out` is the reported
  output. All four bit pairs are preserved. Requested-on/output-off does not
  identify a particular gate; requested-off/output-on can include minimum-on
  timing. Neither input freshness nor a selected source implies switching.
- Fault, UVLO, PI and burst indicators use their reported flags. The desktop
  does not reconstruct hidden capacitance-lockout latches, burst history,
  minimum-on/off timers, latest manual/button timestamps, or ISR safety actions.
  Measurement/persistence reasons share decision 6 and cannot be distinguished
  exactly from these telemetry fields.

## Verification

`tests/test_reported_inputs.py` enumerates all eight decisions, six feedback
phases and 256 combinations of eight CAN/UART validity/freshness bits: 12,288
cases. It checks that source and phase are invariant to unrelated input flags,
budget is unmodified, and unavailable feedback cannot leak into measurements.
Additional cases cover legacy/missing fields, unknown enums, transport staleness,
all four enable-request/output pairs, and consistency across HUD, graphs and CSV.
