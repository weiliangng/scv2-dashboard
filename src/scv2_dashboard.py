#!/usr/bin/env python3
"""Live SCV2 T1/T2 telemetry dashboard with an optional USB CDC CLI.

The dashboard-facing wire contract is documented in ``docs/PROTOCOL.md``.
T1 remains fixed; T2 appends the explicitly versioned controller diagnostics.
"""

from __future__ import annotations

import argparse
from collections import deque
import math
import queue
import socket
import sys
import threading
import time
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
import serial
from PySide6 import QtCore, QtGui, QtWidgets
from serial.tools import list_ports

from hud import HudPage
from wireless import WirelessRecord, WirelessTimeline
from capture_controller import CaptureController
from adaptive_page import AdaptivePage
from board_calibration import BoardCalibrationController
from readonly_diagnostics import parse_d1
from lt8708_debug import parse_l1, Lt8708Page
from setup_page import SetupPage
from telemetry_schema import T2_EXTENSION_FIELDS


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    unit: str = ""


# Positional order from docs/PROTOCOL.md. Keep this list in lockstep with T1.
FIELDS = (
    Field("seq", "Sequence"), Field("adc_hz", "ADC rate", "Hz"),
    Field("usb_drop", "USB drops"), Field("dma_last", "DMA last", "cycles"),
    Field("dma_max", "DMA max", "cycles"), Field("adc_vcap", "ADC Vcap"),
    Field("adc_vbus", "ADC Vbus"), Field("adc_iload", "ADC Iload"),
    Field("adc_iop", "ADC IMONOP"), Field("adc_ion", "ADC IMONON"),
    Field("vc_mV", "Vcap", "mV"), Field("vb_mV", "Vbus", "mV"),
    Field("il_mA", "Iload", "mA"), Field("iop_mA", "IMONOP", "mA"),
    Field("ion_mA", "IMONON", "mA"), Field("io_mA", "Iout", "mA"),
    Field("ic_mA", "Iconv", "mA"), Field("pset_W", "Power setpoint", "W"),
    Field("btn_in", "Button input"), Field("dir_out", "Direction"),
    Field("swen_out", "Switch enable"), Field("mode_out", "Mode pins"),
    Field("rvsoff_out", "RVSOFF"), Field("nsil_out", "NSIL"), Field("led_out", "Status LED"),
    Field("dac1_ch1", "DAC1 CH1"), Field("dac1_ch2", "DAC1 CH2"),
    Field("dac3_ch1", "DAC3 CH1"), Field("dac3_ch2", "DAC3 CH2"),
    Field("mode_req", "Requested mode"), Field("decision", "Control decision"),
    Field("swen_req", "SWEN request"), Field("safe", "Safety"), Field("uvlo", "UVLO"),
    Field("fault_latched", "Fault latch"), Field("fault_bits", "Fault bits"),
    Field("fault_healthy_ms", "Fault recovery", "ms"), Field("can_bus", "CAN RX activity"),
    Field("can_p", "CAN power", "W"), Field("can_p_valid", "CAN power valid"),
    Field("can_p_fresh", "CAN power fresh"), Field("can_e", "CAN energy", "J"),
    Field("can_e_valid", "CAN energy valid"), Field("can_e_fresh", "CAN energy fresh"),
    Field("can_e_disabled", "CAN energy disabled"), Field("can_swen", "CAN SWEN"),
    Field("can_swen_valid", "CAN SWEN valid"), Field("can_swen_fresh", "CAN SWEN fresh"),
    Field("uart_p", "UART power", "W"), Field("uart_p_valid", "UART power valid"),
    Field("uart_p_fresh", "UART power fresh"), Field("uart_e", "UART energy", "J"),
    Field("uart_e_valid", "UART energy valid"), Field("uart_e_fresh", "UART energy fresh"),
    Field("uart_swen_req", "UART SWEN request"), Field("man_p", "Manual power", "W"),
    Field("man_p_valid", "Manual power valid"), Field("man_swen", "Manual SWEN"),
    Field("man_swen_valid", "Manual SWEN valid"), Field("btn_swen", "Button SWEN"),
    Field("btn_swen_valid", "Button SWEN valid"), Field("cap_energy_mJ", "Integrated capacitor energy", "mJ"),
    Field("vcap_max_mV", "Runtime Vcap maximum", "mV"),
    Field("cap_unhealthy", "Capacitor health"), Field("cap_bad_windows", "Bad minute streak"),
    Field("cap_derates", "Voltage derates"), Field("cap_dE_mJ_min", "Last energy gain", "mJ/min"),
    Field("cap_dV_mV_min", "Last voltage gain", "mV/min"),
    Field("can_tx_enqueue_fail", "CAN TX enqueue failures"),
)
T2_FIELDS = FIELDS + tuple(Field(name,name.replace("_"," ")) for name in T2_EXTENSION_FIELDS)
FIELD_BY_NAME = {field.name: field for field in T2_FIELDS}

VALIDITY_FIELD = {
    "can_p": "can_p_valid", "can_e": "can_e_valid", "uart_p": "uart_p_valid",
    "uart_e": "uart_e_valid", "man_p": "man_p_valid",
}

TEXT = {
    "btn_in": ("LOW", "HIGH"), "dir_out": ("NEGATIVE", "POSITIVE"),
    "swen_out": ("OFF", "ON"), "rvsoff_out": ("OFF", "ON"),
    "nsil_out": ("OFF", "ON"), "led_out": ("OFF", "ON"),
    "swen_req": ("OFF", "ON"), "can_swen": ("OFF", "ON"),
    "uart_swen_req": ("OFF", "ON"), "man_swen": ("OFF", "ON"),
    "btn_swen": ("OFF", "ON"), "safe": ("UNSAFE", "SAFE"),
    "uvlo": ("CLEAR", "LOCKOUT"), "fault_latched": ("CLEAR", "LATCHED"),
    "can_bus": ("DOWN", "UP"), "cap_unhealthy": ("HEALTHY", "UNHEALTHY"),
}
for _name in ("can_p_valid", "can_e_valid", "can_swen_valid", "uart_p_valid", "uart_e_valid",
              "man_p_valid", "man_swen_valid", "btn_swen_valid"):
    TEXT[_name] = ("INVALID", "VALID")
for _name in ("can_p_fresh", "can_e_fresh", "can_swen_fresh", "uart_p_fresh", "uart_e_fresh"):
    TEXT[_name] = ("STALE", "FRESH")

MODE_REQUEST = ("EXTERNAL", "MANUAL", "MEASURE", "DIRECT GPIO")
DECISION = ("FAULT DISABLE", "IDLE / UVLO", "NO SOURCE", "MANUAL", "CAN", "UART", "MEASURE", "DIRECT GPIO")
MODE_OUT = ("BITS 00", "ALGORITHM", "BITS 10", "BITS 11")

GRAPH_SWEEP_SECONDS = 30.0
GRAPH_HISTORY_SECONDS = GRAPH_SWEEP_SECONDS
GRAPH_HISTORY_MAX_SAMPLES = 3_600
GRAPH_REFRESH_HZ = 5.0
CAN_DECISION = DECISION.index("CAN")
UART_DECISION = DECISION.index("UART")


def graph_values(sample: dict[str, int]) -> tuple[float, float, float, float, float, float]:
    """Return energy, Vcap, chassis/referee power, capacitor power, and request."""
    energy = math.nan
    if (
        sample["decision"] == CAN_DECISION
        and sample["can_e_valid"]
        and sample["can_e_fresh"]
        and not sample["can_e_disabled"]
    ):
        energy = float(sample["can_e"])
    elif sample["decision"] == UART_DECISION and sample["uart_e_valid"] and sample["uart_e_fresh"]:
        energy = float(sample["uart_e"])

    vcap = sample["vc_mV"] / 1000.0
    p_chassis = sample["vb_mV"] * sample["il_mA"] / 1_000_000.0
    p_limit = math.nan
    # This mirrors SCV2's EXTERNAL input priority: fresh UART power and energy
    # take precedence; otherwise a fresh valid CAN command is used.
    if (
        sample["decision"] == UART_DECISION
        and sample["uart_p_valid"]
        and sample["uart_p_fresh"]
        and sample["uart_e_valid"]
        and sample["uart_e_fresh"]
    ):
        p_limit = float(sample["uart_p"])
    elif sample["decision"] == CAN_DECISION and sample["can_p_valid"] and sample["can_p_fresh"]:
        p_limit = float(sample["can_p"])
    if sample["decision"] == CAN_DECISION and sample.get("feedback") in (2, 3):
        p_limit = sample["held_budget_mW"] / 1000 + (-5 if sample["feedback"] == 3 else 0)
    p_cap = sample["vc_mV"] * sample["io_mA"] / 1_000_000.0
    p_req = float(sample["pset_W"]) - p_chassis
    return energy, vcap, p_chassis, p_limit, p_cap, p_req


class TelemetryHistory:
    """Time-bounded NumPy ring buffer used by the graph renderer."""

    SERIES_COUNT = 7  # elapsed time plus the six values returned by graph_values()

    def __init__(self, max_seconds: float, max_samples: int) -> None:
        self.max_seconds = max_seconds
        self.max_samples = max_samples
        self._data = np.empty((self.SERIES_COUNT, max_samples), dtype=np.float64)
        self._start = 0
        self._size = 0
        self._time_origin: float | None = None

    def __len__(self) -> int:
        return self._size

    def clear(self) -> None:
        self._start = 0
        self._size = 0
        self._time_origin = None

    def append(self, sample: dict[str, int], timestamp: float | None = None) -> None:
        timestamp = time.monotonic() if timestamp is None else timestamp
        if self._time_origin is None:
            self._time_origin = timestamp
        elapsed = timestamp - self._time_origin

        if self._size < self.max_samples:
            write_index = (self._start + self._size) % self.max_samples
            self._size += 1
        else:
            write_index = self._start
            self._start = (self._start + 1) % self.max_samples
        self._data[:, write_index] = (elapsed, *graph_values(sample))

        cutoff = elapsed - self.max_seconds
        while self._size and self._data[0, self._start] < cutoff:
            self._start = (self._start + 1) % self.max_samples
            self._size -= 1

    def snapshot(self) -> tuple[np.ndarray, ...]:
        if not self._size:
            empty = np.empty(0, dtype=np.float64)
            return tuple(empty for _ in range(self.SERIES_COUNT))
        end = self._start + self._size
        if end <= self.max_samples:
            return tuple(row[self._start:end] for row in self._data)
        split = end % self.max_samples
        return tuple(np.concatenate((row[self._start:], row[:split])) for row in self._data)

# T4 removes referee-fit values; T1/T2/T3 retain their historical contracts.
REMOVED_REFEREE_FIELDS={'map_ver','gain_p_ppm','offset_p_uA','gain_n_ppm','offset_n_uA',
                        'windows_p','windows_n','learn_accept','learn_reject','sigma_mJ'}
T4_FIELDS=tuple(field for field in T2_FIELDS if field.name not in REMOVED_REFEREE_FIELDS)

def parse_t1(line: str) -> dict[str, int] | None:
    """Parse one complete T1 CSV line; unrelated CLI output is ignored."""
    parts = line.strip().split(",")
    if not parts or parts[0] not in ("T1","T2","T3","T4"):
        return None
    fields=FIELDS if parts[0]=="T1" else T4_FIELDS if parts[0]=="T4" else T2_FIELDS
    if len(parts) != len(fields) + 1:
        raise ValueError(f"{parts[0]} has {len(parts) - 1} values; expected {len(fields)}")
    try:
        sample = {field.name: int(value, 10) for field, value in zip(fields, parts[1:], strict=True)}
        if parts[0] in ('T3','T4'): sample['power_model_revision'] = int(parts[0][1:])
        return sample
    except ValueError as exc:
        raise ValueError("T1 contains a non-integer value") from exc


def demo_sample(sequence: int) -> dict[str, int]:
    """A valid changing frame for offline UI checks and presentation."""
    t = sequence / 20.0
    sample = {field.name: 0 for field in FIELDS}
    sample.update({
        "seq": sequence, "adc_hz": 100_000, "dma_last": 920 + int(90 * math.sin(t)), "dma_max": 1120,
        "adc_vcap": 2500, "adc_vbus": 2900, "adc_iload": 2050, "adc_iop": 2100, "adc_ion": 2020,
        "vc_mV": 18500 + int(1200 * math.sin(t / 3)), "vb_mV": 24000 + int(400 * math.sin(t / 4)),
        "il_mA": int(2500 * math.sin(t)), "iop_mA": int(2300 * math.sin(t)),
        "ion_mA": int(-1900 * math.sin(t)), "io_mA": int(2200 * math.sin(t)),
        "ic_mA": int(2800 * math.sin(t / 2)), "pset_W": 80, "dir_out": 1, "swen_out": 1,
        "mode_out": 1, "led_out": 1, "dac1_ch1": 2200, "dac1_ch2": 1800, "dac3_ch1": 2048,
        "dac3_ch2": 2048, "mode_req": 0, "decision": 4, "swen_req": 1, "safe": 1,
        "fault_bits": 0, "can_bus": 1, "can_p": 80, "can_p_valid": 1, "can_p_fresh": 1,
        "can_e": 40, "can_e_valid": 1, "can_e_fresh": 1, "can_swen": 1, "can_swen_valid": 1,
        "can_swen_fresh": 1, "cap_energy_mJ": int(5_000_000 * math.sin(t / 10)),
        "vcap_max_mV": 26200, "cap_unhealthy": 0, "cap_bad_windows": 2,
        "cap_derates": 1, "cap_dE_mJ_min": 550000, "cap_dV_mV_min": 50,
        "can_tx_enqueue_fail": 2,
    })
    return sample


class NewlineStreamParser:
    """Reassemble newline-delimited records from arbitrary byte chunks."""

    MAX_BUFFER_BYTES = 1_048_576

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> list[bytes]:
        """Return complete records, excluding their LF delimiter, in arrival order."""
        self._buffer.extend(chunk)
        if len(self._buffer) > self.MAX_BUFFER_BYTES:
            self._buffer.clear()
            raise ValueError("unterminated stream data exceeded 1 MiB")

        records: list[bytes] = []
        while (newline := self._buffer.find(b"\n")) >= 0:
            records.append(bytes(self._buffer[:newline]))
            del self._buffer[:newline + 1]
        return records


class SerialInbox:
    """Bound complete lines independently of the UI/control event queue."""

    MAX_BYTES = 65_536
    MAX_AGE_SECONDS = 0.25

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lines: deque[tuple[bytes, float]] = deque()
        self._bytes = 0
        self.discarded_lines = 0

    def _discard_oldest(self) -> None:
        raw, _ = self._lines.popleft()
        self._bytes -= len(raw)
        self.discarded_lines += 1

    def append(self, raw: bytes, received_at: float) -> None:
        with self._lock:
            while self._lines and (self._lines[0][1] < received_at - self.MAX_AGE_SECONDS or
                                   self._bytes + len(raw) > self.MAX_BYTES):
                self._discard_oldest()
            if len(raw) > self.MAX_BYTES:
                self.discarded_lines += 1
                return
            self._lines.append((raw, received_at))
            self._bytes += len(raw)

    def drain(self, now: float) -> tuple[list[tuple[bytes, float]], int]:
        with self._lock:
            while self._lines and self._lines[0][1] < now - self.MAX_AGE_SECONDS:
                self._discard_oldest()
            lines = list(self._lines)
            self._lines.clear()
            self._bytes = 0
            return lines, self.discarded_lines


class SerialReader(threading.Thread):
    CLI_PROMPT = b"scv2> "
    CLI_TIMEOUT_SECONDS = 5.0

    def __init__(self, port: str, baud: int, enable_telemetry: bool, events: queue.Queue) -> None:
        super().__init__(name="scv2-serial-reader", daemon=True)
        self.port, self.baud, self.enable_telemetry, self.events = port, baud, enable_telemetry, events
        self.stop_requested = threading.Event()
        self.capture = None
        self.commands: queue.Queue[str] = queue.Queue()
        self._serial: serial.Serial | None = None
        self._started_telemetry = False
        self.inbox = SerialInbox()
        self.driver_backlog_bytes = 0
        self.driver_backlog_peak = 0

    def stop(self) -> None:
        self.stop_requested.set()
        connection = self._serial
        if connection is not None:
            try:
                connection.cancel_read()
            except (OSError, serial.SerialException):
                pass

    def submit_command(self, command: str) -> None:
        """Schedule one USB CDC command; all serial I/O remains on this thread."""
        self.commands.put(command)

    def _write_cli(self, command: str) -> None:
        assert self._serial is not None
        if self.capture is not None:
            self.capture.record("serial",event="command: "+command)
        data = command.encode("utf-8") + b"\r\n"
        if self._serial.write(data) != len(data):
            raise serial.SerialTimeoutException("Incomplete CLI write")
        # write_timeout bounds write(); flush() can wait indefinitely on Windows.

    def _read_cli_response(self) -> str:
        """Read through the CLI prompt, which is the firmware's command-complete marker."""
        assert self._serial is not None
        deadline = time.monotonic() + self.CLI_TIMEOUT_SECONDS
        response = bytearray()
        while time.monotonic() < deadline:
            if self.stop_requested.is_set():
                raise InterruptedError("Disconnected while waiting for the CLI response.")
            chunk = self._serial.read(256)
            if chunk:
                if self.capture is not None: self.capture.record("serial",chunk)
                response.extend(chunk)
                if self.CLI_PROMPT in response:
                    return response.decode("utf-8", errors="replace")
        raise TimeoutError(f"No CLI prompt received within {self.CLI_TIMEOUT_SECONDS:g} seconds.")

    def _run_command(self, command: str) -> None:
        """Pause the USB telemetry mirror, execute one command, then restore it."""
        response = ""
        error: str | None = None
        try:
            if self._started_telemetry:
                self._write_cli("telemetry off")
                self._read_cli_response()
            self._write_cli(command)
            response = self._read_cli_response()
        except (OSError, serial.SerialException, TimeoutError, InterruptedError) as exc:
            error = str(exc)
        finally:
            if self._started_telemetry and not self.stop_requested.is_set():
                try:
                    self._write_cli("telemetry on")
                except (OSError, serial.SerialException) as exc:
                    error = error or f"Could not restore USB telemetry: {exc}"
        self._emit(("command_result", command, response, error))

    def _emit(self, message: tuple) -> bool:
        while not self.stop_requested.is_set():
            try:
                self.events.put(message, timeout=0.05)
                return True
            except queue.Full:
                continue
        return False

    def run(self) -> None:
        try:
            self._serial = serial.Serial(self.port, self.baud, timeout=0.05, write_timeout=0.5)
            parser = NewlineStreamParser()
            if self.enable_telemetry:
                self._write_cli("telemetry on")
                self._started_telemetry = True
            if self.capture is not None: self.capture.record("serial",event="connect")
            self._emit(("connected", self.port))
            while not self.stop_requested.is_set():
                try:
                    command = self.commands.get_nowait()
                except queue.Empty:
                    command = None
                if command is not None:
                    self._run_command(command)
                    # A CLI transaction deliberately interrupts the telemetry stream.
                    parser = NewlineStreamParser()
                    continue
                # Drain already available bytes; wait for just one byte when idle.
                # readline() performs a Windows read operation for every byte.
                waiting = self._serial.in_waiting
                self.driver_backlog_bytes = waiting
                self.driver_backlog_peak = max(self.driver_backlog_peak, waiting)
                raw = self._serial.read(min(waiting, 16_384) or 1)
                if not raw:
                    continue
                received_at = time.monotonic()
                if self.capture is not None: self.capture.record("serial",raw,received_at)
                try:
                    for line in parser.feed(raw):
                        self.inbox.append(line + b"\n", received_at)
                except ValueError as exc:
                    self._emit(("parse_error", str(exc)))
        except (OSError, serial.SerialException) as exc:
            self._emit(("error", str(exc)))
        finally:
            if self._serial is not None:
                try:
                    if self._started_telemetry:
                        self._write_cli("telemetry off")
                except (OSError, serial.SerialException):
                    pass
                finally:
                    try:
                        self._serial.close()
                    except (OSError, serial.SerialException):
                        pass
            # Preserve the terminal event even if an abandoned UI queue is full.
            while True:
                try:
                    self.events.put_nowait(("disconnected", self.port))
                    break
                except queue.Full:
                    try:
                        self.events.get_nowait()
                    except queue.Empty:
                        pass


class UdpReader(threading.Thread):
    """Receive raw UART bridge datagrams by binding a local UDP port only."""

    def __init__(self, port: int, events: queue.Queue) -> None:
        super().__init__(name="scv2-udp-reader", daemon=True)
        self.port, self.events = port, events
        self.stop_requested = threading.Event()
        self.capture = None
        self._socket: socket.socket | None = None

    def stop(self) -> None:
        self.stop_requested.set()

    def run(self) -> None:
        try:
            self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._socket.bind(("", self.port))
            self._socket.settimeout(0.2)
            if self.capture is not None: self.capture.record("udp",event="connect")
            self.events.put(("connected", f"UDP :{self.port}"))
            while not self.stop_requested.is_set():
                try:
                    raw, sender = self._socket.recvfrom(65_535)
                except TimeoutError:
                    continue
                if self.capture is not None: self.capture.record("udp",raw)
                self.events.put(("packet", raw, sender))
        except OSError as exc:
            self.events.put(("error", str(exc)))
        finally:
            if self._socket is not None:
                self._socket.close()
            self.events.put(("disconnected", f"UDP :{self.port}"))


class TcpReader(threading.Thread):
    """Receive-only W1 stream, reconnecting without joining separate byte streams."""

    def __init__(self, host: str, port: int, events: queue.Queue, idle_timeout: float = 3.0) -> None:
        super().__init__(name="scv2-tcp-reader", daemon=True)
        self.host, self.port, self.events = host, port, events
        self.idle_timeout = idle_timeout
        self.stop_requested = threading.Event()
        self.capture = None
        self._socket: socket.socket | None = None

    def stop(self) -> None:
        self.stop_requested.set()
        connection = self._socket
        if connection is not None:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _emit(self, message: tuple) -> bool:
        # A full UI queue must not prevent disconnect/closing the application.
        while not self.stop_requested.is_set():
            try:
                self.events.put(message, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def run(self) -> None:
        endpoint = f"TCP {self.host}:{self.port}"
        try:
            while not self.stop_requested.is_set():
                try:
                    with socket.create_connection((self.host, self.port), timeout=1.0) as connection:
                        self._socket = connection
                        connection.settimeout(0.2)
                        if self.capture is not None: self.capture.record("tcp",event="tcp_session")
                        self._emit(("tcp_session", endpoint))
                        last_received = time.monotonic()
                        while not self.stop_requested.is_set():
                            try:
                                raw = connection.recv(16_384)
                            except TimeoutError:
                                if time.monotonic() - last_received >= self.idle_timeout:
                                    raise TimeoutError("No TCP bytes; reconnecting")
                                continue
                            if not raw:
                                raise ConnectionError("Bridge closed the stream")
                            last_received = time.monotonic()
                            if self.capture is not None: self.capture.record("tcp",raw,last_received)
                            if not self._emit(("wireless_packet", raw)):
                                break
                except OSError as exc:
                    self._emit(("tcp_retry", f"{endpoint}: {exc}; retrying…"))
                finally:
                    self._socket = None
                self.stop_requested.wait(0.5)
        finally:
            # A cancelled, full stream may discard queued input, but its terminal
            # event must survive so the Disconnect button can return to Connect.
            while True:
                try:
                    self.events.put_nowait(("disconnected", endpoint))
                    break
                except queue.Full:
                    try:
                        self.events.get_nowait()
                    except queue.Empty:
                        pass


class StatusCard(QtWidgets.QFrame):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.title = QtWidgets.QLabel(title)
        self.value = QtWidgets.QLabel("—")
        self.value.setWordWrap(True)
        self.title.setStyleSheet("font-size: 10px; color: #cbd5e1;")
        self.value.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(2)
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        self._state: str | None = None
        self.set_state("—", "grey")

    def set_state(self, text: str, state: str) -> None:
        backgrounds = {"grey": "#444b55", "green": "#176b48", "red": "#8d2631", "amber": "#8a5a10", "blue": "#1c5683"}
        if self.value.text() != text:
            self.value.setText(text)
        if self._state != state:
            self.setStyleSheet(f"StatusCard {{ background: {backgrounds[state]}; border: 1px solid #718096; border-radius: 5px; }}")
            self._state = state


class Dashboard(QtWidgets.QMainWindow):
    def __init__(self, args: argparse.Namespace) -> None:
        super().__init__()
        self.args = args
        # Offscreen Windows sessions can otherwise resolve "Sans Serif" to a
        # missing font. Register the installed system font for reproducible UI QA.
        app = QtWidgets.QApplication.instance()
        if sys.platform == 'win32' and app.font().family() == 'Sans Serif':
            import os
            from pathlib import Path
            font_path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/segoeui.ttf'
            font_id = QtGui.QFontDatabase.addApplicationFont(str(font_path))
            families = QtGui.QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
            if families:
                app.setFont(QtGui.QFont(families[0], 9))
        self.events: queue.Queue = queue.Queue(maxsize=2000)
        self.reader: SerialReader | UdpReader | TcpReader | None = None
        self.stream_parser = NewlineStreamParser()
        self.wireless_timeline = WirelessTimeline()
        self.tcp_link_up = False
        self.raw_packets: deque[bytes] = deque(maxlen=200)
        self.raw_messages: deque[bytes] = deque(maxlen=500)
        self.data_sample_times: deque[float] = deque()
        self.packet_count = 0
        self.last_packet_time: float | None = None
        self.listen_started_time: float | None = None
        self.last_sender: tuple[str, int] | None = None
        self.connection_error: str | None = None
        self.serial_connected = False
        self.cli_busy = False
        self.demo_sequence = 0
        self.last_sample: dict[str, int] | None = None
        self.last_seq: int | None = None
        self.frame_gaps = 0
        self.serial_host_discards = 0
        self.serial_ui_delay_ms = 0.0
        self.status_cards: dict[str, StatusCard] = {}
        self.numeric_cards: dict[str, StatusCard] = {}
        self.graph_history = TelemetryHistory(GRAPH_HISTORY_SECONDS, GRAPH_HISTORY_MAX_SAMPLES)
        self.graph_curves: tuple[pg.PlotDataItem, ...] = ()
        self.graph_plots: tuple[pg.PlotItem, ...] = ()
        self.graph_sweep_started_at: float | None = None
        self.graphs_dirty = False

        self.setWindowTitle("SCV2 Telemetry Dashboard")
        self.resize(1500, 950)
        self._build_ui()
        self.refresh_ports()

        self.poll_timer = QtCore.QTimer(self)
        self.poll_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.poll_timer.timeout.connect(self.poll_events)
        self.ui_refresh_hz = self.display_refresh_hz()
        self.poll_timer.start(max(1, round(1000 / self.ui_refresh_hz)))
        self.graph_timer = QtCore.QTimer(self)
        self.graph_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.graph_timer.timeout.connect(self.refresh_graphs)
        self.graph_timer.start(round(1000 / GRAPH_REFRESH_HZ))
        self.demo_timer = QtCore.QTimer(self)
        self.demo_timer.timeout.connect(self.add_demo_sample)
        if args.demo:
            self.demo_timer.start(20)
            self.connection.setText("DEMO — simulated T1 telemetry")
            self.packet_status.setText("Simulated packets")
            self.packet_status.setStyleSheet("font-weight: 700; color: #15803d;")
            self.data_rate.setText("Data: demo")
        if args.exit_after:
            QtCore.QTimer.singleShot(int(args.exit_after * 1000), self.close)

    @staticmethod
    def display_refresh_hz() -> float:
        """Use the display cadence as the maximum useful card-refresh rate."""
        screen = QtGui.QGuiApplication.primaryScreen()
        refresh_hz = screen.refreshRate() if screen is not None else 60.0
        return refresh_hz if refresh_hz > 1.0 else 60.0

    def _build_ui(self) -> None:
        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        root_layout = QtWidgets.QVBoxLayout(root)
        root_layout.setContentsMargins(8, 8, 8, 8)

        controls = QtWidgets.QHBoxLayout()
        self.transport_combo = QtWidgets.QComboBox()
        self.transport_combo.addItem("USB serial", "serial")
        self.transport_combo.addItem("UDP listener", "udp")
        self.transport_combo.addItem("Wi-Fi TCP (100 ms)", "tcp")
        self.transport_combo.setCurrentIndex(self.transport_combo.findData(self.args.transport))
        self.transport_combo.currentIndexChanged.connect(self.update_transport_controls)
        self.port_combo = QtWidgets.QComboBox()
        self.port_combo.setMinimumWidth(180)
        self.baud = QtWidgets.QSpinBox()
        self.baud.setRange(1200, 2_000_000)
        self.baud.setValue(self.args.baud)
        self.udp_port = QtWidgets.QSpinBox()
        self.udp_port.setRange(1, 65_535)
        self.udp_port.setValue(self.args.udp_port)
        self.tcp_host = QtWidgets.QLineEdit(getattr(self.args, "tcp_host", "192.168.4.1"))
        self.tcp_host.setPlaceholderText("ESP address")
        self.tcp_host.setMaximumWidth(160)
        self.tcp_port = QtWidgets.QSpinBox()
        self.tcp_port.setRange(1, 65_535)
        self.tcp_port.setValue(getattr(self.args, "tcp_port", 8881))
        self.refresh_button = QtWidgets.QPushButton("Refresh ports")
        self.refresh_button.clicked.connect(self.refresh_ports)
        self.connect_button = QtWidgets.QPushButton("Connect")
        self.connect_button.clicked.connect(self.toggle_connection)
        self.auto_telemetry = QtWidgets.QCheckBox("Enable USB telemetry while connected")
        self.auto_telemetry.setChecked(True)
        self.connection = QtWidgets.QLabel("Disconnected")
        self.connection.setStyleSheet("font-weight: 700;")
        self.packet_status = QtWidgets.QLabel("Not receiving")
        self.packet_status.setStyleSheet("font-weight: 700; color: #64748b;")
        self.data_rate = QtWidgets.QLabel("Data: 0 Hz")
        self.data_rate.setToolTip("TCP: received sample rate over ESP capture time. Serial/UDP: records received in the preceding PC second.")
        self.data_rate.setStyleSheet("font-weight: 700; color: #1d4ed8;")
        controls.addWidget(QtWidgets.QLabel("Source"))
        controls.addWidget(self.transport_combo)
        self.serial_port_label = QtWidgets.QLabel("Port")
        controls.addWidget(self.serial_port_label)
        controls.addWidget(self.port_combo)
        self.baud_label = QtWidgets.QLabel("Baud")
        controls.addWidget(self.baud_label)
        controls.addWidget(self.baud)
        self.udp_label = QtWidgets.QLabel("UDP port")
        controls.addWidget(self.udp_label)
        controls.addWidget(self.udp_port)
        self.tcp_label = QtWidgets.QLabel("ESP host / port")
        controls.addWidget(self.tcp_label)
        controls.addWidget(self.tcp_host)
        controls.addWidget(self.tcp_port)
        controls.addWidget(self.refresh_button)
        controls.addWidget(self.connect_button)
        controls.addWidget(self.auto_telemetry)
        controls.addStretch(1)
        root_layout.addLayout(controls)
        for label in (self.connection, self.packet_status, self.data_rate):
            label.hide()
        self.live_plots = QtWidgets.QCheckBox('Live plots (5 Hz)', self)
        self.live_plots.setChecked(True)
        self.live_plots.hide()
        self.plot_controls = QtWidgets.QWidget(self)
        self.plot_controls.hide()

        self.tabs = QtWidgets.QTabWidget()
        self.hud_page = HudPage(demo=self.args.demo)
        self.graphs_page = self._graphs_page()
        self.recordings = CaptureController(self)
        self.board_calibration=BoardCalibrationController(self)
        self.adaptive=AdaptivePage(self.save_learned_checkpoint,lambda:self.live_plots.isChecked(),self.board_calibration.start,self.toggle_pi)
        self.setup=SetupPage(self,self.adaptive)
        self.tabs.addTab(self.hud_page, "HUD")
        self.tabs.addTab(self.setup, "Setup")
        self.tabs.addTab(self._readouts_page(), "Readouts")
        self.tabs.addTab(self.graphs_page, "Graphs")
        self.tabs.addTab(self._command_page(), "USB CLI")
        self.lt8708 = Lt8708Page()
        self.tabs.addTab(self.lt8708, "LT8708 debug")
        self.tabs.setCurrentWidget(self.hud_page)
        self.tabs.currentChanged.connect(self._tab_changed)
        root_layout.addWidget(self.tabs)
        capture_bar = QtWidgets.QHBoxLayout()
        self.capture_status = QtWidgets.QLabel('Recording: not active')
        self.capture_status.setWordWrap(True)
        self.capture_status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.capture_folder = QtWidgets.QPushButton('Open recording folder')
        self.capture_folder.clicked.connect(self.open_capture_folder)
        capture_bar.addWidget(self.capture_status, 1)
        capture_bar.addWidget(self.capture_folder)
        self.new_recording = QtWidgets.QPushButton('New recording…')
        self.new_recording.clicked.connect(self.recordings.record)
        self.stop_recording = QtWidgets.QPushButton('Stop recording')
        self.stop_recording.clicked.connect(self.recordings.stop_record)
        self.export_recording = QtWidgets.QPushButton('Export telemetry…')
        self.export_recording.clicked.connect(self.recordings.export)
        for button in (self.new_recording, self.stop_recording, self.export_recording):
            capture_bar.addWidget(button)
        root_layout.addLayout(capture_bar)
        self.capture_timer = QtCore.QTimer(self)
        self.capture_timer.timeout.connect(self.refresh_capture_status)
        self.capture_timer.start(1000)
        self.refresh_capture_status()
        self.update_transport_controls()
        self.plot_controls.hide()

    def refresh_capture_status(self) -> None:
        recorder = self.recordings.recorder
        path = getattr(recorder, 'path', None)
        self.capture_folder.setEnabled(path is not None)
        if recorder.error:
            text = f'Recording ERROR: {recorder.error} | {path}'
        elif recorder.active:
            text = f'Recording: {path} | chunks {recorder.written:,}; dropped {recorder.dropped:,}'
        elif path is not None:
            text = f'Recording stopped: {path} | chunks {recorder.written:,}; dropped {recorder.dropped:,}'
        else:
            text = 'Recording: not active. Connecting starts raw telemetry capture automatically.'
        self.new_recording.setEnabled(self.reader is not None and not self.args.demo)
        self.stop_recording.setEnabled(recorder.active)
        self.export_recording.setEnabled(path is not None or bool(self.recordings.recent))
        if self.recordings.export_note:
            text += ' | ' + self.recordings.export_note
        self.capture_status.setText(text)
        self.capture_status.setStyleSheet('color:#b91c1c;' if recorder.error or recorder.dropped else '')
        self.capture_status.setToolTip('Raw ingress includes T4 measurements, L1 local-identifier diagnostics, '
            'D2 board identity and CLI traffic. L1 snapshots are not an exact replay of every learner update.')

    def open_capture_folder(self) -> None:
        path = getattr(self.recordings.recorder, 'path', None)
        if path is not None:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def using_udp(self) -> bool:
        return self.transport_combo.currentData() == "udp"

    def using_tcp(self) -> bool:
        return self.transport_combo.currentData() == "tcp"

    def update_transport_controls(self) -> None:
        udp = self.using_udp()
        tcp = self.using_tcp()
        network = udp or tcp
        connected = self.reader is not None
        self.port_combo.setEnabled(not network and not connected)
        self.baud.setEnabled(not network and not connected)
        self.refresh_button.setEnabled(not network and not connected)
        self.auto_telemetry.setEnabled(not network and not connected)
        for widget in (self.serial_port_label, self.port_combo, self.baud_label, self.baud,
                       self.refresh_button, self.auto_telemetry):
            widget.setVisible(not network)
        self.udp_port.setEnabled(udp and not connected)
        self.udp_label.setVisible(udp)
        self.udp_port.setVisible(udp)
        for widget in (self.tcp_label, self.tcp_host, self.tcp_port):
            widget.setVisible(tcp)
            widget.setEnabled(not connected)
        self.transport_combo.setEnabled(not connected)
        command_available = self.usb_calibration_available() and not self.cli_busy and not self.board_calibration.busy
        if hasattr(self,"adaptive"):self.adaptive.set_command_enabled(command_available)
        self.command_input.setEnabled(command_available)
        self.command_button.setEnabled(command_available)
        if command_available:
            self.command_hint.setText("Telemetry is paused only while the command runs, then restored automatically.")
        elif network:
            self.command_hint.setText("Wireless telemetry is receive-only. Use USB for CLI commands.")
        elif connected:
            self.command_hint.setText("Commands require Enable USB telemetry while connected, selected before connecting.")
        else:
            self.command_hint.setText("Connect through USB serial with USB telemetry enabled to send a CLI command.")

    def _card_grid(self, title: str, names: list[str], columns: int = 4) -> QtWidgets.QGroupBox:
        box = QtWidgets.QGroupBox(title)
        grid = QtWidgets.QGridLayout(box)
        grid.setSpacing(6)
        for index, name in enumerate(names):
            card = StatusCard(FIELD_BY_NAME[name].label)
            self.status_cards[name] = card
            grid.addWidget(card, index // columns, index % columns)
        return box

    def _value_grid(self, title: str, names: list[str], columns: int = 4) -> QtWidgets.QGroupBox:
        box = QtWidgets.QGroupBox(title)
        grid = QtWidgets.QGridLayout(box)
        grid.setSpacing(6)
        for index, name in enumerate(names):
            card = StatusCard(FIELD_BY_NAME[name].label)
            self.numeric_cards[name] = card
            grid.addWidget(card, index // columns, index % columns)
        return box

    def _readouts_page(self) -> QtWidgets.QWidget:
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        page = QtWidgets.QWidget()
        layout = QtWidgets.QGridLayout(page)
        layout.addWidget(self._value_grid("Calibrated electrical values", ["vb_mV", "vc_mV", "il_mA", "iop_mA", "ion_mA", "io_mA", "ic_mA", "pset_W", "cap_energy_mJ"]), 0, 0)
        layout.addWidget(self._value_grid("Raw ADC values", ["adc_vcap", "adc_vbus", "adc_iload", "adc_iop", "adc_ion"]), 0, 1)
        layout.addWidget(self._value_grid("DAC values", ["dac1_ch1", "dac1_ch2", "dac3_ch1", "dac3_ch2"]), 1, 0)
        layout.addWidget(self._value_grid("Command values", ["can_p", "can_e", "uart_p", "uart_e", "man_p"]), 1, 1)
        layout.addWidget(self._value_grid("Capacitor health", ["vcap_max_mV", "cap_bad_windows", "cap_derates", "cap_dE_mJ_min", "cap_dV_mV_min"]), 2, 0)
        layout.addWidget(self._value_grid("Telemetry and diagnostics", ["seq", "adc_hz", "usb_drop", "dma_last", "dma_max", "fault_healthy_ms", "can_tx_enqueue_fail"]), 2, 1)
        layout.addWidget(self._card_grid("Physical I/O", ["btn_in", "dir_out", "swen_out", "mode_out", "rvsoff_out", "nsil_out", "led_out"]), 3, 0)
        layout.addWidget(self._card_grid("Control and safety", ["mode_req", "decision", "swen_req", "safe", "uvlo", "fault_latched", "fault_bits", "cap_unhealthy"]), 3, 1)
        layout.addWidget(self._card_grid("CAN", ["can_bus", "can_p_valid", "can_p_fresh", "can_e_valid", "can_e_fresh", "can_e_disabled", "can_swen", "can_swen_valid", "can_swen_fresh"]), 4, 0)
        layout.addWidget(self._card_grid("UART and manual", ["uart_p_valid", "uart_p_fresh", "uart_e_valid", "uart_e_fresh", "uart_swen_req", "man_p_valid", "man_swen", "man_swen_valid", "btn_swen", "btn_swen_valid"]), 4, 1)
        scroll.setWidget(page)
        return scroll

    def _graphs_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)

        controls = QtWidgets.QHBoxLayout()
        sweep_label = QtWidgets.QLabel("30 s oscilloscope sweep — trace clears at the end of each pass")
        sweep_label.setStyleSheet("font-weight: 700;")
        clear_button = QtWidgets.QPushButton("Clear history")
        clear_button.clicked.connect(self.clear_graph_history)
        self.graph_status = QtWidgets.QLabel("No graph samples")
        self.graph_status.setStyleSheet("color: #64748b;")
        controls.addWidget(sweep_label)
        controls.addWidget(clear_button)
        controls.addStretch(1)
        controls.addWidget(self.graph_status)
        layout.addLayout(controls)

        pg.setConfigOptions(antialias=False)
        canvas = pg.GraphicsLayoutWidget()
        layout.addWidget(canvas, 1)
        specs = (
            ("Energy Buffer (Virtual)", "J", 0.0, 70.0),
            ("V_Cap", "V", 0.0, 30.0),
            ("P_Chassis and P_Limit", "W", -50.0, 400.0),
            ("P_Cap and P_Req", "W", -260.0, 260.0),
        )
        plots: list[pg.PlotItem] = []
        positions = ((0, 0), (0, 1), (1, 0), (1, 1))
        for (title, unit, y_min, y_max), (row, column) in zip(specs, positions, strict=True):
            plot = canvas.addPlot(row=row, col=column, title=title)
            plot.showGrid(x=True, y=True, alpha=0.2)
            plot.setLabel("left", unit)
            plot.setDownsampling(auto=True, mode="peak")
            plot.setClipToView(True)
            plot.disableAutoRange(axis=pg.ViewBox.YAxis)
            plot.setYRange(y_min, y_max, padding=0.0)
            plot.setMouseEnabled(x=True, y=False)
            plot.setXRange(0.0, GRAPH_SWEEP_SECONDS, padding=0.0)
            plot.setLimits(xMin=0.0, xMax=GRAPH_SWEEP_SECONDS, minXRange=0.1, maxXRange=GRAPH_SWEEP_SECONDS)
            if plots:
                plot.setXLink(plots[0])
            plots.append(plot)
        plots[2].setLabel("bottom", "Sweep time", units="s")
        plots[3].setLabel("bottom", "Sweep time", units="s")
        plots[2].addLegend(offset=(10, 10))
        plots[-1].addLegend(offset=(10, 10))

        self.graph_plots = tuple(plots)
        self.graph_curves = (
            plots[0].plot(pen=pg.mkPen("#a855f7", width=1), connect="finite"),
            plots[1].plot(pen=pg.mkPen("#2563eb", width=1), connect="finite"),
            plots[2].plot(name="P_Chassis", pen=pg.mkPen("#dc2626", width=1), connect="finite"),
            plots[2].plot(name="P_Limit", pen=pg.mkPen("#2563eb", width=1), connect="finite"),
            plots[3].plot(name="P_Cap", pen=pg.mkPen("#16a34a", width=1), connect="finite"),
            plots[3].plot(name="P_Req", pen=pg.mkPen("#f59e0b", width=1), connect="finite"),
        )
        return page

    def _tab_changed(self, _index: int) -> None:
        self.plot_controls.setVisible(self.tabs.currentWidget() is self.graphs_page or
            (self.tabs.currentWidget() is self.setup and self.setup.stages.currentRow()==4))
        self.refresh_visible_plots()

    def refresh_visible_plots(self) -> None:
        current=self.tabs.currentWidget()
        if current is self.graphs_page:self.refresh_graphs(force=True)
        elif current is self.setup and self.setup.stages.currentRow()==4:self.adaptive.render_plots(force=True)

    def clear_graph_history(self) -> None:
        self.graph_history.clear()
        self.graph_sweep_started_at = None
        self.graphs_dirty = True
        self.refresh_graphs(force=True)

    def record_graph_sample(self, sample: dict[str, int], timestamp: float | None = None) -> None:
        timestamp = time.monotonic() if timestamp is None else timestamp
        if self.graph_sweep_started_at is None:
            self.graph_sweep_started_at = timestamp
        elif timestamp - self.graph_sweep_started_at >= GRAPH_SWEEP_SECONDS:
            self.graph_history.clear()
            self.graph_sweep_started_at = timestamp
        self.graph_history.append(sample, timestamp)
        self.graphs_dirty = True

    def refresh_graphs(self, force: bool = False) -> None:
        if self.tabs.currentWidget() is not self.graphs_page:
            return
        if not force and (not self.live_plots.isChecked() or not self.graphs_dirty):
            return

        elapsed, *series = self.graph_history.snapshot()
        for curve, values in zip(self.graph_curves, series, strict=True):
            curve.setData(elapsed, values)
        self.graphs_dirty = False

        if not elapsed.size:
            self.graph_status.setText(
                f"No graph samples | 30 s sweep | {GRAPH_REFRESH_HZ:.0f} Hz redraw cap"
            )
            return
        self.graph_status.setText(
            f"{elapsed.size:,} samples | sweep {elapsed[-1]:.1f} / {GRAPH_SWEEP_SECONDS:.0f} s | "
            f"{GRAPH_REFRESH_HZ:.0f} Hz redraw cap"
        )

    def _command_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        warning = QtWidgets.QLabel(
            "Commands are sent only over the SCV2 USB CDC connection. They can change hardware state; use a safe bench setup."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("font-weight: 700; color: #b45309;")
        self.command_hint = QtWidgets.QLabel()
        self.command_hint.setWordWrap(True)
        command_row = QtWidgets.QHBoxLayout()
        self.command_input = QtWidgets.QLineEdit()
        self.command_input.setPlaceholderText("For example: status")
        self.command_input.returnPressed.connect(self.send_command)
        self.command_button = QtWidgets.QPushButton("Send command")
        self.command_button.clicked.connect(self.send_command)
        command_row.addWidget(QtWidgets.QLabel("SCV2 CLI command"))
        command_row.addWidget(self.command_input, 1)
        command_row.addWidget(self.command_button)
        self.command_result = QtWidgets.QPlainTextEdit()
        self.command_result.setReadOnly(True)
        self.command_result.setPlaceholderText("Command responses appear here.")
        layout.addWidget(warning)
        layout.addWidget(self.command_hint)
        layout.addLayout(command_row)
        layout.addWidget(self.command_result, 1)
        return page

    def send_command(self) -> None:
        command = self.command_input.text().strip()
        if not command:
            return
        if "\r" in command or "\n" in command:
            QtWidgets.QMessageBox.warning(self, "One command at a time", "Enter one SCV2 CLI command without a line break.")
            return
        if not self.usb_calibration_available() or self.cli_busy or self.board_calibration.busy:
            return
        self.command_input.clear()
        self.command_input.setEnabled(False)
        self.command_button.setEnabled(False)
        self._send_cli_command(command)

    def _send_cli_command(self, command):
        self.cli_busy = True
        self.command_hint.setText(f"Running: {command}")
        self.reader.submit_command(command)
        self.update_transport_controls()

    def toggle_pi(self):
        if not self.usb_calibration_available() or self.cli_busy or self.board_calibration.busy:
            return
        sample = self.adaptive.sample
        flags = sample.get('learn_flags', 0)
        if not self.adaptive.sample_fresh() or not flags & 256:
            return
        # Command the opposite of the board-reported state; the button text is
        # updated only from subsequent T2/T4 telemetry.
        self._send_cli_command('learn pi ' + ('off' if flags & 512 else 'on'))

    def usb_calibration_available(self):
        setup_busy=hasattr(self,'setup') and self.setup.job is not None
        return not setup_busy and isinstance(self.reader,SerialReader) and self.serial_connected and self.auto_telemetry.isChecked()

    def save_learned_checkpoint(self):
        self.board_calibration.start('checkpoint')

    def refresh_ports(self) -> None:
        selected = self.selected_port() or self.args.port
        self.port_combo.clear()
        ports = list(list_ports.comports())
        self.port_combo.addItems([f"{port.device} — {port.description}" for port in ports])
        if not selected:
            stm=[p.device for p in ports if getattr(p,'vid',None)==0x0483 and getattr(p,'pid',None)==0x5740]
            if len(stm)==1:selected=stm[0]
        if selected:
            found=next((i for i,p in enumerate(ports) if p.device==selected),None)
            if found is None:
                # Re-enumeration must not silently redirect a selected STM32 to an ESP console.
                self.port_combo.addItem(f'{selected} — waiting for device')
                found=self.port_combo.count()-1
            self.port_combo.setCurrentIndex(found)
        else:
            self.port_combo.setCurrentIndex(-1)
            self.port_combo.setPlaceholderText('Select the intended device')
        if hasattr(self,'setup'):self.setup.refresh_esp_ports()

    def selected_port(self) -> str:
        return self.port_combo.currentText().split(" — ", 1)[0].strip()

    def toggle_connection(self) -> None:
        if hasattr(self,'setup') and self.setup.job is not None:
            return
        if self.reader is not None:
            self.reader.stop()
            self.connect_button.setEnabled(False)
            self.command_input.setEnabled(False)
            self.command_button.setEnabled(False)
            return
        self.stream_parser = NewlineStreamParser()
        self.wireless_timeline = WirelessTimeline()
        self.tcp_link_up = False
        self.last_seq = None
        self.frame_gaps = 0
        self.serial_host_discards = 0
        self.serial_ui_delay_ms = 0.0
        self.packet_count = 0
        self.data_sample_times.clear()
        self.last_packet_time = None
        self.listen_started_time = time.monotonic()
        self.last_sender = None
        self.connection_error = None
        self.clear_graph_history()
        self.hud_page.reset()
        self.hud_page.wireless = self.using_tcp()
        self.adaptive.clear_diagnostics()
        self.lt8708.clear()
        self.setup.clear_session()
        if self.using_tcp():
            host = self.tcp_host.text().strip()
            if not host:
                QtWidgets.QMessageBox.warning(self, "No ESP address", "Enter the ESP bridge address.")
                return
            self.reader = TcpReader(host, self.tcp_port.value(), self.events, self.args.packet_timeout)
            self.connection.setText(f"Connecting to {host}:{self.tcp_port.value()}…")
        elif self.using_udp():
            self.reader = UdpReader(self.udp_port.value(), self.events)
            self.connection.setText(f"Binding UDP :{self.udp_port.value()}…")
        else:
            port = self.selected_port()
            if not port:
                QtWidgets.QMessageBox.warning(self, "No serial port", "Connect the SCV2 USB device, then click Refresh ports.")
                return
            self.reader = SerialReader(port, self.baud.value(), self.auto_telemetry.isChecked(), self.events)
            self.connection.setText(f"Connecting to {port}…")
        try:
            endpoint=(f'{self.tcp_host.text()}:{self.tcp_port.value()}' if self.using_tcp() else
                      f'UDP :{self.udp_port.value()}' if self.using_udp() else self.selected_port())
            self.recordings.begin_live_capture(endpoint)
        except (OSError,ValueError) as exc:
            self.reader=None
            QtWidgets.QMessageBox.warning(self,'Telemetry recording unavailable',str(exc))
            return
        self.reader.capture = self.recordings.recorder
        self.reader.start()
        self.connect_button.setText("Disconnect")
        self.packet_status.setText("Waiting for packets…")
        self.packet_status.setStyleSheet("font-weight: 700; color: #b45309;")
        self.update_transport_controls()

    def add_demo_sample(self) -> None:
        self.demo_sequence += 1
        self.consume_sample(demo_sample(self.demo_sequence))

    def poll_events(self) -> None:
        latest_sample: dict[str, int] | None = None
        while True:
            try:
                message = self.events.get_nowait()
            except queue.Empty:
                break
            event, data, *extra = message
            if event == "sample":
                if self.last_seq is not None and data["seq"] > self.last_seq + 1:
                    self.frame_gaps += data["seq"] - self.last_seq - 1
                self.last_seq = data["seq"]
                self.record_graph_sample(data)
                self.hud_page.accumulate_sample(data)
                latest_sample = data
            elif event in ("packet", "wireless_packet"):
                sample = self.consume_packet(data, extra[0] if extra else None,
                                             wireless=event == "wireless_packet")
                if sample is not None:
                    latest_sample = sample
            elif event == "tcp_session":
                # Never append the next connection to a truncated previous line.
                self.stream_parser = NewlineStreamParser()
                self.tcp_link_up = True
                self.connection_error = None
                self.connection.setText(f"Connected: {data}")
                self.last_packet_time = None
                self.listen_started_time = time.monotonic()
                self.update_transport_controls()
            elif event == "tcp_retry":
                self.tcp_link_up = False
                self.connection.setText(data)
            elif event == "connected":
                self.connection.setText(f"Connected: {data}")
                self.serial_connected = isinstance(self.reader, SerialReader)
                self.update_transport_controls()
            elif event == "error":
                self.connection_error = data
                self.connection.setText(f"Error: {data}")
                self.packet_status.setText("Receiver error")
                self.packet_status.setStyleSheet("font-weight: 700; color: #b91c1c;")
            elif event == "parse_error":
                self.connection.setText(f"Ignored malformed telemetry: {data}")
            elif event == "command_result":
                command, response, error = data, extra[0], extra[1]
                self.cli_busy = False
                if error is None:
                    clean_response = response.replace("scv2> ", "").strip()
                    self.command_result.appendPlainText(f"> {command}\n{clean_response or '(no response)'}\n")
                    self.command_hint.setText("Command complete; USB telemetry restored.")
                else:
                    self.command_result.appendPlainText(f"> {command}\nERROR: {error}\n")
                    self.command_hint.setText("Command failed; attempted to restore USB telemetry.")
                self.board_calibration.handle_result(command,response,error)
                self.update_transport_controls()
            elif event == "disconnected":
                self.board_calibration.disconnected()
                self.cli_busy = False
                self.recordings.recorder.record(self.transport_combo.currentData(),event="disconnect")
                self.recordings.recorder.stop()
                self.reader = None
                self.serial_connected = False
                self.tcp_link_up = False
                self.connect_button.setEnabled(True)
                self.connect_button.setText("Connect")
                if not self.args.demo and self.connection_error is None:
                    self.connection.setText("Disconnected")
                    self.packet_status.setText("Not receiving")
                    self.packet_status.setStyleSheet("font-weight: 700; color: #64748b;")
                self.update_transport_controls()
        if isinstance(self.reader, SerialReader):
            now = time.monotonic()
            lines, self.serial_host_discards = self.reader.inbox.drain(now)
            if lines:
                self.serial_ui_delay_ms = max(0.0, (now - lines[-1][1]) * 1000)
            for raw, received_at in lines:
                sample = self.consume_packet(raw, None, received_at=received_at)
                if sample is not None:
                    latest_sample = sample
        if latest_sample is not None:
            self.consume_sample(latest_sample, record_history=False, hud_already_accumulated=True)
        self.update_packet_status()
        self.update_data_rate()
        self.hud_page.set_transport_context(self.hud_context())
        self.hud_page.refresh_quality(link_down=not self.args.demo and self.using_tcp() and not self.tcp_link_up)

    def consume_packet(self, raw: bytes, sender: tuple[str, int] | None,
                       wireless: bool = False, received_at: float | None = None) -> dict[str, int] | None:
        """Retain incoming chunks and parse complete records across chunk boundaries."""
        self.raw_packets.append(raw)
        self.packet_count += 1
        received_at = time.monotonic() if received_at is None else received_at
        self.last_packet_time = received_at
        if sender is not None:
            self.last_sender = sender
        try:
            records = self.stream_parser.feed(raw)
        except ValueError as exc:
            self.connection.setText(f"Stream reset: {exc}")
            return None
        latest_sample: dict[str, int] | None = None
        for raw_record in records:
            self.raw_messages.append(raw_record)
            try:
                # UART data is raw bytes; replacement keeps malformed UTF-8 display-safe.
                line = raw_record.decode("utf-8", errors="replace")
                envelope = WirelessRecord.parse(line) if wireless else None
                payload = envelope.telemetry if envelope else line
                local = parse_l1(payload)
                if local is not None:
                    if envelope is not None:
                        _, rebooted = self.wireless_timeline.append(envelope, sample=False)
                        if rebooted:
                            self.lt8708.clear(); self.clear_graph_history(); self.hud_page.reset(); self.last_seq = None
                    self.lt8708.set_diagnostics(local, received_at)
                    continue
                diagnostics = parse_d1(payload)
                if diagnostics is not None:
                    if envelope is not None:
                        _, rebooted = self.wireless_timeline.append(envelope, sample=False)
                        if rebooted:
                            self.clear_graph_history()
                            self.hud_page.reset()
                            self.last_seq = None
                    self.adaptive.set_diagnostics(diagnostics, received_at)
                    self.setup.set_diagnostics(diagnostics, received_at)
                    continue
                sample = parse_t1(payload)
                if sample is not None:
                    sample_time = received_at
                    if envelope is not None:
                        sample_time, rebooted = self.wireless_timeline.append(envelope)
                        if rebooted:
                            self.clear_graph_history()
                            self.hud_page.reset()
                            self.last_seq = None
                    if self.last_seq is not None:
                        delta = (sample["seq"] - self.last_seq) & 0xFFFFFFFF
                        if 1 < delta < 0x80000000:
                            self.frame_gaps += delta - 1
                        elif delta >= 0x80000000:
                            # SCV2 can reboot independently of the ESP clock.
                            self.hud_page.reset()
                    self.last_seq = sample["seq"]
                    if envelope is None:
                        self.data_sample_times.append(received_at)
                    self.adaptive.observe_sample(sample)
                    self.setup.observe_sample(sample,received_at)
                    self.recordings.live_sample(sample, sample_time, (id(self.reader), envelope.boot_id if envelope else None))
                    self.record_graph_sample(sample, sample_time)
                    self.hud_page.accumulate_sample(sample, received_at)
                    latest_sample = sample
            except ValueError as exc:
                self.connection.setText(f"Ignored malformed telemetry: {exc}")
        return latest_sample

    def update_packet_status(self) -> None:
        if self.args.demo or self.reader is None:
            return
        if self.using_tcp() and not self.tcp_link_up:
            self.packet_status.setText("TCP reconnecting…")
            self.packet_status.setStyleSheet("font-weight: 700; color: #b45309;")
            return
        if self.last_packet_time is None:
            waiting = time.monotonic() - (self.listen_started_time or time.monotonic())
            if waiting >= self.args.packet_timeout:
                text, color = f"No packets received for {waiting:.1f} s", "#b91c1c"
            else:
                text, color = "Waiting for packets…", "#b45309"
        else:
            age = time.monotonic() - self.last_packet_time
            if age >= self.args.packet_timeout:
                text, color = f"No packets for {age:.1f} s", "#b91c1c"
            else:
                source = f" from {self.last_sender[0]}:{self.last_sender[1]}" if self.last_sender else ""
                unit = "chunks" if self.using_tcp() else "packets"
                text, color = f"Receiving: {self.packet_count} {unit}{source}", "#15803d"
        self.packet_status.setText(text)
        self.packet_status.setStyleSheet(f"font-weight: 700; color: {color};")

    def update_data_rate(self) -> None:
        if self.args.demo:
            return
        if self.using_tcp():
            timeline = self.wireless_timeline
            self.data_rate.setText(f"ESP: {timeline.sample_hz:.1f} Hz")
            self.data_rate.setToolTip(
                f"Received records per ESP capture second. Last record queued {timeline.queue_age_ms:.1f} ms "
                f"before batch preparation; ESP drops/errors since boot: {timeline.bridge_drops}. "
                "Network delivery age is unknown; PC time does not set graph spacing.")
            return
        cutoff = time.monotonic() - 1.0
        while self.data_sample_times and self.data_sample_times[0] < cutoff:
            self.data_sample_times.popleft()
        self.data_rate.setText(f"Data: {len(self.data_sample_times)} Hz")
        if isinstance(self.reader, SerialReader):
            self.data_rate.setText(
                f"Data: {len(self.data_sample_times)} Hz | UI: {self.serial_ui_delay_ms:.0f} ms "
                f"| Host discarded: {self.serial_host_discards}")
            self.data_rate.setToolTip(
                f"Driver input queue: {self.reader.driver_backlog_bytes} bytes "
                f"(session peak {self.reader.driver_backlog_peak}). "
                "UI delay is time since Python received the latest displayed line; "
                "it excludes USB/driver delay. Host discarded counts complete lines removed "
                "at 250 ms or 64 KiB to keep the display current. USB drops is the firmware's "
                "cumulative output-queue counter; sequence gaps can include intentional CLI pauses. "
                "Absolute device-to-screen age is unknown without MCU timestamps.")
        else:
            self.data_rate.setToolTip("")

    def hud_context(self):
        return dict(usb_ports=self.setup.usb_ports, serial_open=self.serial_connected,
                    using_tcp=self.using_tcp(), tcp_up=self.tcp_link_up,
                    queue_age_ms=self.wireless_timeline.queue_age_ms,
                    stream_boot_id=self.wireless_timeline.boot_id,
                    bridge=self.setup.bridge, bridge_at=self.setup.bridge_at)

    def consume_sample(self, sample: dict[str, int], record_history: bool = True,
                       hud_already_accumulated: bool = False) -> None:
        if record_history:
            self.recordings.live_sample(sample, time.monotonic(), "demo" if self.args.demo else "direct")
            self.record_graph_sample(sample)
        self.last_sample = sample
        if self.setup.sample is not sample:self.setup.observe_sample(sample,time.monotonic())
        self.adaptive.set_sample(sample)
        self.lt8708.set_sample(sample)
        self.hud_page.set_transport_context(self.hud_context())
        self.hud_page.set_sample(sample, already_accumulated=hud_already_accumulated)
        for name, card in self.numeric_cards.items():
            if name == "cap_energy_mJ":
                card.set_state(f"{sample[name] / 1000.0:,.3f} J", "blue")
                continue
            if name == "vcap_max_mV":
                card.set_state(f"{sample[name] / 1000.0:,.3f} V", "blue")
                continue
            if name == "cap_dE_mJ_min":
                card.set_state(f"{sample[name] / 1000.0:,.3f} J/min", "blue")
                continue
            if name == "can_tx_enqueue_fail":
                text, state = status_text_and_state(name, sample)
                card.set_state(text, state)
                continue
            if name in VALIDITY_FIELD:
                text, state = status_text_and_state(name, sample)
                card.set_state(text, state)
                continue
            if name not in sample:
                card.set_state("—", "grey")
                continue
            field = FIELD_BY_NAME[name]
            suffix = f" {field.unit}" if field.unit else ""
            card.set_state(f"{sample[name]:,}{suffix}", "blue")
        for name, card in self.status_cards.items():
            text, state = status_text_and_state(name, sample)
            card.set_state(text, state)
        if not self.using_tcp() or self.tcp_link_up:
            label = "Receiving" if self.using_tcp() else "Live"
            self.connection.setText(f"{label} — gaps: {self.frame_gaps}  |  Telemetry sequence: {sample['seq']}")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if not self.setup.can_close():
            event.ignore()
            return
        if self.reader is not None:
            self.reader.stop()
            self.reader.join(timeout=1.0)
        self.recordings.shutdown()
        event.accept()


def status_text_and_state(name: str, sample: dict[str, int]) -> tuple[str, str]:
    value = sample[name]
    if name in VALIDITY_FIELD:
        valid = sample[VALIDITY_FIELD[name]]
        field = FIELD_BY_NAME[name]
        if name == "can_e" and sample["can_e_disabled"]:
            return "DISABLED", "grey"
        return (f"{value} {field.unit}" if valid else "INVALID"), ("blue" if valid else "grey")
    if name == "mode_req":
        return enum_text(MODE_REQUEST, value), "amber" if value == 3 else "blue"
    if name == "decision":
        if 0 <= value < len(DECISION):
            color = "red" if value == 0 else "grey" if value in (1, 2) else "amber" if value == 7 else "green"
            return DECISION[value], color
        return f"UNKNOWN ({value})", "red"
    if name == "mode_out":
        return enum_text(MODE_OUT, value), "green" if value == 1 else "amber"
    if name == "fault_bits":
        labels = {0: "NO FAULT", 1: "VBUS OVP", 2: "VCAP OVP", 3: "VBUS + VCAP OVP"}
        return labels.get(value, f"UNKNOWN (0x{value:X})"), "green" if value == 0 else "red"
    if name == "can_tx_enqueue_fail":
        return f"{value:,}", "green" if value == 0 else "red"
    if name in TEXT:
        off, on = TEXT[name]
        text = on if value else off
        if name in {"safe"}:
            return text, "green" if value else "red"
        if name in {"uvlo", "fault_latched", "cap_unhealthy"}:
            return text, "red" if value else "green"
        if name.endswith("_valid") or name.endswith("_fresh"):
            return text, "green" if value else "grey"
        return text, "green" if value else "grey"
    return str(value), "blue"


def enum_text(values: tuple[str, ...], value: int) -> str:
    return values[value] if 0 <= value < len(values) else f"UNKNOWN ({value})"


def self_test() -> None:
    from hud import bar_geometry, hud_values
    from hud_config import HUD_CONFIG
    from session_capture import measurement_row
    assert measurement_row(0,demo_sample(0))["seq"] == 0

    hud_sample = {**demo_sample(0), "vc_mV": 26300, "vb_mV": 24000,
                  "il_mA": 10000, "io_mA": -2500}
    hud = hud_values(hud_sample)
    assert hud.fraction == 1.0 and hud.potential_w == -160.0 and hud.current_a == -2.5
    assert math.isclose(hud.energy_j, 1660.056)
    assert hud_values({**hud_sample, "pset_W": 0}).potential_w == -160.0
    assert hud_values({**hud_sample, "io_mA": 4000}).potential_w == hud.potential_w
    assert hud_values({**hud_sample, "can_p_fresh": 0}).potential_w is None
    geometry = bar_geometry(1000, 1, 50, 15)
    assert geometry["power_left"] == geometry["tip"]
    assert geometry["power_left"] + geometry["power_width"] > geometry["origin"] + geometry["span"]
    assert geometry["current_width"] == geometry["span"] / 2
    assert HUD_CONFIG.current_full_scale_a == 15

    class FakeSerial:
        def __init__(self, chunks: list[bytes]) -> None:
            self.chunks = deque(chunks)
            self.writes: list[bytes] = []

        def write(self, data: bytes) -> int:
            self.writes.append(data)
            return len(data)

        def flush(self) -> None:
            pass

        def read(self, _size: int) -> bytes:
            return self.chunks.popleft() if self.chunks else b""

    values = demo_sample(42)
    line = "T1," + ",".join(str(values[field.name]) for field in FIELDS)
    parsed = parse_t1(line)
    assert parsed == values
    negative_energy = {**values, "cap_energy_mJ": -1234}
    negative_line = "T1," + ",".join(str(negative_energy[field.name]) for field in FIELDS)
    assert parse_t1(negative_line)["cap_energy_mJ"] == -1234
    assert parse_t1("CLI ready") is None
    assert status_text_and_state("decision", parsed) == ("CAN", "green")
    assert status_text_and_state("can_p", {**parsed, "can_p_valid": 0}) == ("INVALID", "grey")
    assert status_text_and_state("cap_unhealthy", {**parsed, "cap_unhealthy": 1}) == ("UNHEALTHY", "red")
    assert status_text_and_state("can_tx_enqueue_fail", {**parsed, "can_tx_enqueue_fail": 0}) == ("0", "green")
    assert status_text_and_state("can_tx_enqueue_fail", parsed) == ("2", "red")
    energy, vcap, p_chassis, p_limit, p_cap, p_req = graph_values(parsed)
    assert energy == 40.0
    assert math.isclose(vcap, parsed["vc_mV"] / 1000.0)
    assert math.isclose(p_chassis, parsed["vb_mV"] * parsed["il_mA"] / 1_000_000.0)
    assert p_limit == parsed["can_p"]
    assert math.isclose(p_cap, parsed["vc_mV"] * parsed["io_mA"] / 1_000_000.0)
    assert math.isclose(p_req, parsed["pset_W"] - p_chassis)
    uart_energy = graph_values({
        **parsed, "decision": UART_DECISION, "uart_p": 100, "uart_p_valid": 1,
        "uart_p_fresh": 1, "uart_e": 23, "uart_e_valid": 1, "uart_e_fresh": 1,
    })
    assert uart_energy[0] == 23.0
    assert uart_energy[3] == 100.0
    assert math.isnan(graph_values({**parsed, "decision": CAN_DECISION, "can_e_fresh": 0})[0])
    assert math.isnan(graph_values({**parsed, "decision": DECISION.index("MANUAL")})[0])
    assert math.isnan(graph_values({**parsed, "can_p_fresh": 0})[3])
    history = TelemetryHistory(max_seconds=2.0, max_samples=3)
    for offset in range(4):
        history.append({**parsed, "seq": offset}, timestamp=10.0 + offset)
    history_elapsed, *_history_values = history.snapshot()
    assert len(history) == 3
    assert np.array_equal(history_elapsed, np.array([1.0, 2.0, 3.0]))
    history.append(parsed, timestamp=14.5)
    history_elapsed, *_history_values = history.snapshot()
    assert np.array_equal(history_elapsed, np.array([3.0, 4.5]))
    history.clear()
    assert len(history) == 0
    stream = NewlineStreamParser()
    assert stream.feed(b"CLI ready\nT1,1") == [b"CLI ready"]
    assert stream.feed(b",2\r\nlast") == [b"T1,1,2\r"]
    assert stream.feed(b" message\n") == [b"last message"]
    wireless = WirelessTimeline()
    for i in range(10):
        captured_us = 5_000_000_000 + i * 10_000
        envelope = WirelessRecord.parse(f"W1,17,{captured_us},5000100000,0,{line}")
        stamp, rebooted = wireless.append(envelope)
        assert parse_t1(envelope.telemetry) == values
        assert math.isclose(stamp, i / 100) and not rebooted
    assert wireless.sample_hz == 100
    diagnostic_line = ('D1,1000,12345678,003A000E35354B1332303432,40000000,617,4,600,400,'
                       '2000000,153000,-3000000,2199000,600000,2,0,750,-125,1250000,600,50000,500000')
    diagnostic = parse_d1(diagnostic_line)
    assert diagnostic['spread_p_uA'] == 153000 and diagnostic['gain_eligible'] == 2
    envelope = WirelessRecord.parse(f'W1,17,5000100000,5000200000,0,{diagnostic_line}')
    assert parse_d1(envelope.telemetry) == diagnostic
    wireless.append(envelope, sample=False)
    assert wireless.sample_hz == 100
    command_events: queue.Queue = queue.Queue()
    command_reader = SerialReader("COM1", 115200, True, command_events)
    fake_serial = FakeSerial([b"ok\r\nscv2> ", b"status output\r\nscv2> "])
    command_reader._serial = fake_serial  # Test the serial-thread transaction without hardware.
    command_reader._started_telemetry = True
    command_reader._run_command("status")
    assert fake_serial.writes == [b"telemetry off\r\n", b"status\r\n", b"telemetry on\r\n"]
    assert command_events.get_nowait() == ("command_result", "status", "status output\r\nscv2> ", None)
    print("T1/T2/D1/W1 parsers, ESP timeline, HUD model/geometry, graph history, stream buffering, and USB CLI self-test passed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="COM port to open, for example COM8")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--transport", choices=("serial", "udp", "tcp"), default="serial", help="Initial input source")
    parser.add_argument("--udp-port", type=int, default=14551, help="Local UDP port to bind when using the UDP listener")
    parser.add_argument("--tcp-host", default="192.168.4.1", help="ESP bridge address")
    parser.add_argument("--tcp-port", type=int, default=8881, help="ESP timestamped UART1 TCP port")
    parser.add_argument("--packet-timeout", type=float, default=3.0, help="Seconds without a packet before showing a timeout")
    parser.add_argument("--demo", action="store_true", help="Show simulated telemetry without hardware")
    parser.add_argument("--exit-after", type=float, help="Close automatically after this many seconds (test helper)")
    parser.add_argument("--self-test", action="store_true", help="Validate CSV parsing and display rules, then exit")
    args = parser.parse_args()
    if not 1 <= args.udp_port <= 65_535:
        parser.error("--udp-port must be between 1 and 65535")
    if not 1 <= args.tcp_port <= 65_535:
        parser.error("--tcp-port must be between 1 and 65535")
    if args.packet_timeout <= 0:
        parser.error("--packet-timeout must be positive")
    if args.self_test:
        self_test()
        return 0
    app = QtWidgets.QApplication(sys.argv)
    app.setStyle("Fusion")
    window = Dashboard(args)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
