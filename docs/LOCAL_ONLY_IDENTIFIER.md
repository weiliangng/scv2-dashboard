# T4 / D2 local-only protocol

This describes source changes, not the currently flashed firmware. It supersedes
the candidate's T3 referee-calibration semantics only when the new image is used.

T1, T2, T3 and D1 retain their historical parsing contracts. T4 has 83 integer
payload fields: take T2's 93 fields in order and remove exactly these ten:

    map_ver, gain_p_ppm, offset_p_uA, gain_n_ppm, offset_n_uA,
    windows_p, windows_n, learn_accept, learn_reject, sigma_mJ

They are absent, not zero-valued learned corrections. Dashboard records parsed
T4 with `power_model_revision = 4`. Existing full-column CSV exports can leave
the removed historical columns empty. The T4 stream still includes PI trim
`pi_trim_mW`, PI integral `pi_z_mW`, held budget, feedback phase, algorithm,
flags, local checkpoint generation, static fallback A/B, and measurements.

Relevant T4 flags:

| Bit | Meaning |
|---:|---|
| 0 | Unused; no referee learner is armed |
| 1 | Local model dirty |
| 2 | Local checkpoint restored |
| 3 | Checkpoint save requested |
| 4 | Local model reset pending |
| 5 | Last checkpoint save failed |
| 6 | Referee PI active |
| 7 | Burst operation |
| 8 | Runtime PI on/off control supported |
| 9 | PI enabled |
| 10 | Unset; old T3 referee power-fit marker does not apply |
| 11 | Local identifier only; referee gain/offset regression absent |

Algorithm 0 retains the existing legacy policy, 1 selects PI with static
feedforward, and 2 selects PI with qualified local-model feedforward. Existing
CLI mode spelling `adaptive` remains an alias for mode 2; it does not enable a
referee fit. Existing source/safety/SWEN policy and PI anti-windup remain active.

D2 has four payload fields:

    D2,controller_ms,build_tag,uid,reset_flags

The last three retain D1's 8/24/8 hexadecimal widths. D2 reports identity only;
there are no fabricated referee-fit counters or uncertainty values. L1 retains
its original 50-integer payload and alternating direction cadence. L1's global
feedforward/trim values describe the active converter, not two simultaneous
converters. It remains a periodic diagnostic snapshot, not exact training replay.

Wireless W1 may wrap T4 and D2. The new ESP allowlist accepts those prefixes
without adding any network command path. The old flashed bridge does not yet
support them; direct STM32 USB does not require the bridge update.

`learn set` and the old referee-math diagnostic are removed. `learn status`
reports local-only mode/feedback/flags/checkpoint, local lock mask, PI trim and
PI integral. `learn reset` requires UVLO and switching off, clears the local
identifier, and then permits guarded local checkpointing through `learn save`.
Dashboard old referee-map files cannot be imported/exported on T4 firmware.

LTA4 stores the local model with calibration fingerprint, generation, CRC and
commit marker. ADP1 and combined LTA3 checkpoints are intentionally not imported.
The existing two 48-word logical slots and physical EEPROM region are retained.
