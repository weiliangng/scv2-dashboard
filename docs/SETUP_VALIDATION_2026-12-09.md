# Setup validation, 2026-12-09

The firmware images are the exact directly committed bus-off tested pair in
`firmware/bundle.json`. The dashboard change adds desktop orchestration; no
additional work is introduced into either STM32 control loop.

## Software and distribution

- 86 dashboard unit/integration tests, including wrong targets/layouts, bad
  downloads, offline reuse, timeouts/cancellation, allowlisted option writes,
  UID recheck, bootloader-held ESP verification, stale telemetry, source policy,
  bounded calibration guidance, WLAN restoration and missing COM handling.
- Source self-test and actual-control offscreen walkthroughs: Setup guarded
  inspect/program, fake persistent backup, report export, board and stale states;
  existing USB calibration export/reset/load/save acknowledgement.
- Actual public firmware downloads match the tested SHA-256 values. The paired
  manifest downloads/validates from the dashboard repository. Official standalone
  esptool 4.11.0 archive hash, extraction and executable version checks pass;
  CubeProgrammer 2.23.0 version and ST-LINK enumeration pass.
- Canonical Windows package/self-test and packaged offscreen UI smoke are part
  of the build checks. No alternate-named dashboard executable or generated
  firmware image is committed by this workflow.

## Physical STM32 walkthrough

The user had confirmed DC bus off and authorized installation. The test also
required fresh telemetry with UVLO active, Vbus below 1 V and SWEN off before
using the explicit programmer transaction. No load/power enable commands were
sent. USB and ST-LINK remain independently powered.

The actual Setup buttons performed target inspection, UID/128 KiB validation,
12 KiB persistent-region backup, option-byte review, application programming
and verification, boot-bit readback, and USB reconnection. The same D1 UID/build,
fresh T2, UVLO and SWEN off were verified. All four map values and the 440
accepted-observation count survived. Raw ingress recording reported no drops.
The three boot bits already matched; the hardware trial therefore did not
exercise changing factory-default option bytes. That path is covered by fake
programmer command checks and still needs a factory-board walkthrough.

Two actual integration differences were corrected: CubeProgrammer calls the
capacity `NVM size`, and transient USB re-enumeration must preserve the selected
STM32 COM device instead of falling through to an ESP console. Both have tests.

The first programming trial left a fault record with a RAM PC and HFSR.DEBUGEVT
set during flash-loader handoff. Calibration was retained and the app recovered.
Adding `-rst` to the same CubeProgrammer download/verify transaction resets the
MCU before debugger detach. The repeated physical transaction then added **zero
crash-journal bytes/entries** and passed boot/UID/calibration checks. EEPROM
housekeeping bytes can still change across application boots; byte-identical
whole persistent flash is not required. Both snapshots and the earlier fault
record were preserved rather than erased. This finding concerns this explicit
programming transaction; it does not identify a cause for unrelated past faults.

## ESP and remaining qualification

The exact rc2 image previously passed physical UART/HTTP/TCP/Wi-Fi/dashboard
interoperability checks. The new Setup ESP inspection reached a real error path:
COM5 enumerated, but both standalone and previously working Python esptool 4.11.0
received no bootloader data; an EN reset also produced no USB boot output.
No flash write was reached in that failed attempt. After the user power-cycled
ESP USB, the actual Setup buttons successfully identified the classic ESP32 and
4 MB flash, wrote the exact full image, verified it before final boot, and
confirmed the expected source fingerprint and unique AP name over USB. No
manual BOOT press or eFuse write was needed.

The real Setup Wi-Fi flow then joined the bridge on the primary adapter under
the user's existing permission, checked HTTP identity, received live T2/D1 at
100.0001 Hz with zero sequence gaps or recorder drops/errors, saved an explicit
bridge/STM32 pairing locally, and restored the previous network automatically.
Wireless calibration mutation controls remained disabled. The temporary WLAN
profile and restoration record were removed on success. No powered load was
enabled; the board remained in UVLO with switching off.

The ESP programming command keeps the loader active after write and performs
full-image verification before final reset, so normal boot cannot change NVS
between those operations. Fake command tests verify that ordering. There are
no eFuse writes and full-image NVS replacement requires explicit acknowledgement.

Powered-robot calibration accuracy, stability thresholds, EMI and range remain
unqualified. The stability display uses sampled T2/D1 changes, not original
accepted-window regressors. No synthetic observation history is presented as
measured evidence. Device-specific reports, serial identities, calibration files
and raw flash backups remain local and are excluded from Git.
