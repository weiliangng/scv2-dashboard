# Board render

`board-top.png` is the user-provided `SMT2611195641_T.png`, copied unchanged.
HUD displays the full top view and scales/caches it for the current viewport.

Connector functions were checked against SCV2's EasyEDA project
`ProPrj_supercap v0.1_2026-02-15.epro`, PCB `641ce040986642b296385110a6132f4b`:
CN1 = CSNOUT/capacitor, CN2 = VBUSIN, U1 = VBUSOUT/load, U14 = external UART,
U11/U12 = the same CAN bus, U13 = debug UART on pin 4. USB is drawn at its
actual connector. Both CAN markers show the same bus evidence, not independent
cable detection. See SCV2 `docs/ESP_BRIDGE_WIRING.md` for electrical wiring.
