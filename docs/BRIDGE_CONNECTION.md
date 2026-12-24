# Connect through the ESP32 bridge

These instructions follow the SCV2 configuration in
[ESP-Serial-Bridge commit 90e4d72](https://github.com/weiliangng/ESP-Serial-Bridge/tree/90e4d7272b9f297321b9a8ff5b83ece618563d09).
They require a bridge already programmed with the timestamped SCV2 TCP firmware
and a powered SCV2 debug-UART source. Joining Wi-Fi is separate from receiving
valid STM32 measurements. No programming is needed merely to connect a viewer.

## Defaults verified in the ESP source

| Setting | Current SCV2 build |
|---|---|
| Wi-Fi mode | Access point (`MODE_AP`) |
| Network name | `SCV2-Bridge-` plus the last three AP MAC bytes, six uppercase hex digits |
| Default Wi-Fi password | `33013401`; use the configured value if changed |
| Bridge address | `192.168.4.1`, subnet mask `255.255.255.0` |
| Dashboard connection | **Wi-Fi TCP (100 ms)**, port **8881** |
| Read-only status page | `http://192.168.4.1/status` |
| ESP USB debug console | 115200 baud |
| STM32 capture input | ESP UART1 at 921600 baud, 8-N-1 |
| Record envelope | W1 with unchanged T1/T2/T3/T4/D1/D2/L1 payloads |
| TCP viewers | One at a time |

`SCV2_UNIQUE_AP` overrides the legacy `SSID "3301"` macro in this build; look
for the generated `SCV2-Bridge-XXXXXX` name. The ESP's USB boot log prints its
actual AP name, bridge ID and source fingerprint. Ports 8880/8882 in the generic
configuration are not the SCV2 telemetry endpoint. Live dashboard transports
are USB serial and Wi-Fi TCP.

## Method 1 — Windows Wi-Fi, then the dashboard

1. Power the already-programmed bridge and SCV2. Confirm the intended physical
   UART wiring, compatible logic voltage and common ground; this guide does not
   infer wiring from the software pin definitions.
2. In Windows Wi-Fi settings, select the bridge's exact
   `SCV2-Bridge-XXXXXX` network and enter its configured password. The default is
   `33013401`. An Internet-unavailable indication is normal for this local AP.
3. In the dashboard's shared toolbar choose **Wi-Fi TCP (100 ms)**. Set host
   **192.168.4.1** and port **8881**, then click **Connect**.
4. Confirm measured values arrive and the recording counter advances. The
   browser status page below helps distinguish a reachable ESP from a missing
   STM32 UART stream. Close other TCP viewers if a connection is refused.
5. When finished, disconnect the dashboard, then rejoin your normal Wi-Fi in
   Windows. This method uses Windows directly; the dashboard cannot restore a
   previous profile it did not save.

## Method 2 — Dashboard Setup helper

1. Leave live telemetry disconnected and open **Setup → 3 Connect**.
2. Click **List Wi-Fi adapters** and select the actual Windows adapter. Enter
   the exact generated bridge SSID and its password.
3. Click **Connect to bridge Wi-Fi…** and confirm the proposed Wi-Fi change.
   The helper saves the previous profile for restoration. Firmware downloads
   are not required for an already-programmed bridge, and joining does not
   program either device. Download anything needed for a later programming task
   before leaving an Internet network.
4. Click **Check bridge status**, then choose **Wi-Fi TCP (100 ms)** in the main
   toolbar, host **192.168.4.1**, port **8881**, and click **Connect**.
5. Disconnect live telemetry before clicking **Restore previous Wi-Fi** in
   Setup. If Windows denies the join operation, check Wi-Fi/location permissions
   or use Method 1. A listed secondary adapter may share its primary radio.

Wi-Fi association and opening the telemetry socket are separate actions. The
helper does not automatically connect the TCP viewer. Do not click Program as
part of a normal viewing session; Setup's default firmware bundle is older than
the current T4/D2/L1 bridge/board pair.

## Identify the SSID from the ESP USB console

If the network is not obvious, open the **ESP32's** USB-to-UART console at
**115200 baud** and inspect its boot output. The current firmware prints:

```text
AP: SCV2-Bridge-<six hex digits>; bridge ID: ...; source: ...
SCV2 timestamped TCP: UART1 port 8881, 100 ms batches
```

That console is ESP debug output, not the SCV2 USB CLI or a second copy of STM32
measurements. Do not select the ESP console as the dashboard's wired SCV2 port.
Console programs may toggle reset lines on opening; any reset interrupts the
bridge stream. Inspect the boot log during an intentional setup/restart, not
as an unnoticed operation during a measurement.

## Read-only reachability and stream checks

While connected to the AP, open `http://192.168.4.1/status` in a browser or use:

```powershell
Invoke-RestMethod http://192.168.4.1/status
Test-NetConnection 192.168.4.1 -Port 8881
```

The port test briefly occupies the telemetry endpoint, so run it before opening
the dashboard or after disconnecting it. The HTTP request is read-only and can
be used for bridge status independently.

- `firmware`, `source_id`, `device_id` and `ssid` identify the responding bridge.
- Increasing `records` and a recent `telemetry_age_ms` show recognized UART
  records are being captured. Age `-1` means no corresponding record yet.
- An HTTP response alone does not prove the STM32 is powered, its UART wiring is
  correct, or the converter is transferring power. Check baud, wiring and prefix
  compatibility if the bridge responds but measurements do not arrive.
- `drops` includes bounded-buffer discards while no viewer is attached. It is
  diagnostic, not a one-for-one count of missing measurements. Inspect connected
  sequence continuity and `uart_errors` when investigating loss.

The dashboard reconnects TCP automatically. The ESP batches for about 100 ms,
keeps bounded queues and does not replay a disconnected client's backlog. These
are buffering policies, not an absolute latency guarantee. The stream is
receive-only: network bytes cannot become STM32 UART commands. Use SCV2 USB
for CLI/control operations.

## Custom station-mode builds

The generic sketch also has a `MODE_STA` branch that joins configured
`SSID`/`PASSWD` and prints its acquired IP. For an intentionally customized
station-mode image, put the PC on that network and use the console-reported
address with TCP port 8881; do not assume the AP address applies. This is a
custom-build path, not the default AP workflow or a radio mode selectable in
the dashboard. The documented bench trial used AP mode.

## Source references

- [config.h](https://github.com/weiliangng/ESP-Serial-Bridge/blob/90e4d7272b9f297321b9a8ff5b83ece618563d09/config.h): mode, password, IP, UART, TCP and batching defaults.
- [ESP-Serial-Bridge.ino](https://github.com/weiliangng/ESP-Serial-Bridge/blob/90e4d7272b9f297321b9a8ff5b83ece618563d09/ESP-Serial-Bridge.ino): AP/station setup and USB boot messages.
- [scv2_wireless.h](https://github.com/weiliangng/ESP-Serial-Bridge/blob/90e4d7272b9f297321b9a8ff5b83ece618563d09/scv2_wireless.h): generated AP identity, one-client TCP, status and capture behavior.
- [Bridge trial](https://github.com/weiliangng/ESP-Serial-Bridge/blob/90e4d7272b9f297321b9a8ff5b83ece618563d09/docs/validation-2026-12-24.md): recorded physical UART/Wi-Fi verification.
