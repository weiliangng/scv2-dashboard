# Test Lab

Test Lab is a batch controller simulator and a passive robot-session viewer. Its
default controller executes the same HAL-free C PI and weighted learner as
the STM32 through a host library. The plant, fast ISR and hardware wrappers
remain behavioral models; this is not a complete STM32 CPU emulator. No Lab simulation action sends hardware commands.

## One setup, one run

1. Select an **Experiment**. The preset applies immediately; there is no Load or
   Apply step. It preserves the chosen algorithm and imported seed.
2. Select an **Algorithm** in the same panel:
   - **Adaptive - applied-DAC weighted** (default): integrated applied DAC/DIR/SWEN
     observations, weighted by estimated uncertainty.
   - **Adaptive - strict windows**: the earlier all-or-nothing learning baseline.
   - **PI - fixed calibration**: energy PI with firmware calibration fixed.
   - **Existing firmware policy**: mirrored legacy hysteresis/burst behavior.
3. Choose initial conditions, duration and noise seed, then click **Run experiment**.

All algorithms share SCV2's 2 ms filtered load, 25/30 W burst-mode selection,
original 10/20/50/60 J burst state machine, capacitor locks and SWEN dwell.
PI/adaptive replace only the high-power margins with continuous regulation
toward 30 J. There is no 30 J direction gate. PI integration holds during bursts;
the weighted learner accounts for actual applied DAC/DIR/SWEN. Healthy-CAN packet gaps retain fast compensation with a 50 W startup default
or the last received budget minus 5 W. PI integration and learning hold. A
separate electrical CAN-down waveform follows the usual source shutdown. The
intentional energy sentinel remains a separate firmware command.

Algorithm selection is authoritative. Advanced JSON excludes fields controlled
by the form; duplicate fields are rejected rather than silently overwritten.
Generated experiments own their load/budget/bus settings. Those manual controls
are enabled only for Custom steady load. Settings freeze while calculating.
Only progress changes during a run; complete trajectories appear afterward.

**60 s startup: accelerate, brake, reverse / both noise** repeats six 10 s
forward/back cycles. Every five-second leg requests 1.4 s at 300 W acceleration,
0.8 s cruise (120/160 W), 1.8 s at -100 W regeneration and 1 s stopped at 25 W.
Backward acceleration consumes positive power. This is a prescribed electrical
load, not a mechanical speed/torque model. Base demand passes through the 10 Hz
filter and 2000 W/s slew limiter. Independent physical and measurement noise
extend to 1 kHz and up to 50 W each. The 5 F plant starts at 20 V; referee buffer
starts at 30 J. Physical stored energy and referee buffer are separate quantities.

**Calibration + retention - 210 s** runs the same continuous sequence as the CLI
validation: 60 s startup calibration, 40 s idle, 15 s near-budget demand, 20 s
random motion, 20 s accelerate/brake, 15 s noisy idle, 10 s energy dropout, 10 s
combined dropout, then 20 s repeated calibration motion. Plant, PI and learner
state remain continuous across stages. The optional **Compare: freeze
calibration at 60 s** runs the identical demand/noise again while stopping
learning after the first minute. PI stays active. Duration can be shortened for
previews; previews shorter than 60 s do not evaluate retention.

Other choices are the 26 combined-noise catalog cases, Custom steady load, and
Recorded robot load trace. Advanced settings contains the remaining plant/noise
parameters and calibration import/reset. Algorithms are not hidden in preset
buttons. The common supervisor cannot be selected independently of the algorithm.

## Results and the matching report

- **Control:** actual load, simulated source power, source setpoint, referee
  buffer/received feedback, target reference and capacitor voltage.
- **Calibration:** charge/discharge gains and offsets, injected simulation
  reference lines, and the frozen comparison when requested.
- **Learning:** accepted per-direction windows, observation uncertainty and SWEN.
- **Retention:** maximum gain/offset displacement from the final pre-60 s map.
  This is enabled when a retention run actually reaches the later stages.
- **Run details:** effective configuration, metrics, stage schedule and checkpoints.

Metrics distinguish overall buffer RMS error from affine calibration-map RMS
error over the fixed +/-2 to 8 A grid. Injected references are simulation truth,
not real-board measurements. Phase shading and a 60 s line identify the
calibration boundary in retention runs. The full trajectory is retained; the
live telemetry history limit does not truncate simulation results.

**Export results** writes the exact displayed trajectory, effective settings,
metrics, learning state and plot images to one result directory, plus
`report.html`. With comparison enabled it includes `frozen_comparison.csv`.
The report exports the Lab plots and data; it does not rerun a different model.
The completion message links to this report. The earlier validation report
contains multiple seeds and tolerance runs; one Lab run displays its own selected
seed and settings, not a precomputed multi-run aggregate.

## Calibration state

Advanced settings -> Import calibration reads an adaptive simulator
`controller_state.json`. Weighted state includes the information matrix,
excitation statistics, gains and offsets. Selecting another experiment retains
this seed. Reset seed restores firmware calibration. A fresh observation anchor
is established on each independent run; importing a calibration does not carry
physical capacitor state or PI state. Use the continuous retention experiment
when those states must remain continuous.

Learning remains in the child controller simulator process. UI widgets select
settings and present returned results; they do not fit calibration. Physical
firmware, telemetry T1 field order and USB command semantics are unchanged.
Unknown inputs, ADC rails and railed referee readings retain rejection rules.
The uncertainty model is heuristic; good calibration does not resolve physical
storage limits or guarantee tight 30 J control. See the SCV2 simulation README
for equations, assumptions and the validation scope.

## Robot sessions

Use the separate **Robot sessions** tab for recording and playback. Connect a
source using the dashboard transport toolbar, then Start recording. The recorder
captures raw transport chunks before plotting drops. Stop recording flushes the
session. Open recording / Play / pause / Restart playback inspect captured data;
playback speed applies only here. These actions never learn parameters.

Export of a recording contains raw telemetry fields and a passive measurement
projection, not inferred learned calibration. Calibration and retention panels
are disabled for real telemetry because the present board does not report that
state. W1 TCP capture times and epochs are preserved; serial/UDP timing uses host
receipt time. Queue drops, corrupt records and writer errors are reported.

To run a counterfactual simulation from a recording, open it first, then choose
Recorded robot load trace in Simulation. The longest uninterrupted epoch supplies
measured load, bus voltage and budget. Missing/stale inputs remain unavailable.
The simulator generates its own plant response and referee energy. Recorded
energy is playback data, not an external desktop training target.

## Shared implementation and verification

`scv2/simulation/scv2_sim` is the single installable `scv2-simulator` package.
Install it with `uv pip install --python .venv/Scripts/python.exe -e ../scv2`
(or install a wheel of the same package). Both CLI and dashboard import it
directly. There is no simulator source tree or synchronization script in this
repository. PyInstaller bundles the installed dependency for standalone use. No graph is loaded live during simulation.

Minimum buffer, time at zero and PASS/FAIL are computed at every physics step
for both ideal and referee buffers, including between plotted samples. The
export contains those exact checks; a historical result without them says
Not measured. A simulation with depletion is shown as FAIL.

Run source tests and `--self-test`, headless UI smoke, package build and packaged
self-test. `scripts/review-lab-ui.py` exercises the actual selectors/Run button,
records setup/running/result screenshots, checks 1360 and 1280 px layouts and
exports a matching report. `--full` runs the entire online/frozen comparison and
compares its 21,000 rows against the CLI validation trajectories. Generated
review artifacts live in `.build/lab-ui-review` and are not committed.

Build with `scripts/build-dashboard-exe.ps1 -Incremental`. It closes running SCV2
dashboard instances and overwrites only `SCV2-Dashboard.exe`; no alternate-named
executables are produced. Tests use fake transports or localhost, not a robot.


## Board calibration telemetry

For a real robot run, open **Board calibration** while receiving T2 telemetry.
This tab displays board-reported gains, offsets, applied coefficients, PI state,
packet/link state and EEPROM checkpoint status. It does no desktop fitting.
**Save learned checkpoint** is available on the USB command connection and
queues `learn save`; the STM32 waits for an eligible SWEN-off window.
T1 remains readable and explicitly says learned calibration is not reported.
Raw sessions retain T2; exported measurement CSV includes `reported_` extension
columns in wire integer units. See PROTOCOL.md for scales and flags.
