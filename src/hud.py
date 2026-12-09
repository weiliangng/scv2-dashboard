"""Voltage-derived energy/potential power and independent measured-current HUD."""

from collections import deque
from dataclasses import dataclass
import time

from PySide6 import QtCore, QtGui, QtWidgets

from hud_config import HUD_CONFIG, HudConfig
from board_hud import BoardInstruments


@dataclass(frozen=True)
class HudValues:
    voltage_v: float
    load_w: float
    current_a: float
    energy_j: float
    fraction: float
    budget_w: float | None
    budget_source: str
    potential_w: float | None
    status: int


class HudAverager:
    """Fixed-count boxcar average for the HUD's three analogue measurements."""

    def __init__(self, sample_count: int) -> None:
        if not isinstance(sample_count, int) or sample_count <= 0:
            raise ValueError("sample_count must be a positive integer")
        self.sample_count = sample_count
        self.samples: deque[tuple[float, float, float]] = deque()
        self.sums = [0.0, 0.0, 0.0]

    def reset(self) -> None:
        self.samples.clear()
        self.sums[:] = (0.0, 0.0, 0.0)

    def add(self, sample: dict[str, int]) -> tuple[float, float, float]:
        values = (sample["vc_mV"] / 1000.0,
                  sample["vb_mV"] * sample["il_mA"] / 1_000_000.0,
                  sample["io_mA"] / 1000.0)
        if len(self.samples) == self.sample_count:
            removed = self.samples.popleft()
            for index, value in enumerate(removed):
                self.sums[index] -= value
        self.samples.append(values)
        for index, value in enumerate(values):
            self.sums[index] += value
        return tuple(total / len(self.samples) for total in self.sums)


def hud_values(sample: dict[str, int], cfg: HudConfig = HUD_CONFIG,
               measurements: tuple[float, float, float] | None = None) -> HudValues:
    """Adapt T1 without claiming it contains the averaged 0x077 load sample."""
    voltage, load, current = measurements or (
        sample["vc_mV"] / 1000.0,
        sample["vb_mV"] * sample["il_mA"] / 1_000_000.0,
        sample["io_mA"] / 1000.0,
    )
    energy = min(cfg.capacity_j, max(0.0, 0.5 * cfg.bank_capacitance_f *
                                   (max(0.0, voltage)**2 - cfg.cap_cutoff_v**2)))
    # Follow EXTERNAL source arbitration, even when safety inhibits switching.
    # pset_W is intentionally not used: burst control can modify that setpoint.
    budget, source = None, "No fresh referee input"
    if sample["mode_req"] != 0:
        source = "Referee budget inactive in this mode"
    elif all(sample[k] for k in ("uart_p_valid", "uart_p_fresh", "uart_e_valid", "uart_e_fresh")):
        budget, source = float(sample["uart_p"]), "UART"
    elif sample["can_p_valid"] and sample["can_p_fresh"]:
        budget, source = float(sample["can_p"]), "CAN"
    if sample["mode_req"] == 0 and sample.get("can_link") and sample.get("feedback") in (2, 3):
        budget = sample["held_budget_mW"] / 1000 + (-5 if sample["feedback"] == 3 else 0)
        source = "CAN startup default" if sample["feedback"] == 2 else "CAN held budget (-5 W)"
    status = (sample["fault_bits"] & 0x03) | (
        0x04 if sample["can_p_valid"] and sample["can_p_fresh"] else 0)
    return HudValues(voltage, load, current, energy,
                     energy / cfg.capacity_j, budget, source,
                     None if budget is None else budget - load, status)


def bar_geometry(width: float, fraction: float, power: float | None,
                 current: float, cfg: HudConfig = HUD_CONFIG) -> dict[str, float]:
    """Logical pixels including reserved overflow space at both energy ends."""
    span = width / (1 + 2 * cfg.power_overlay_span_ratio)
    origin = cfg.power_overlay_span_ratio * span
    tip = origin + max(0.0, min(1.0, fraction)) * span
    power = power or 0.0
    power_width = cfg.power_overlay_span_ratio * span * min(abs(power) / cfg.power_full_scale_w, 1)
    zero = origin + span / 2
    current_width = span / 2 * min(abs(current) / cfg.current_full_scale_a, 1)
    return dict(origin=origin, span=span, tip=tip, power_width=power_width,
                power_left=tip if power >= 0 else tip - power_width,
                zero=zero, current_width=current_width,
                current_left=zero if current >= 0 else zero - current_width)


class PowerBars(QtWidgets.QWidget):
    def __init__(self, cfg: HudConfig = HUD_CONFIG) -> None:
        super().__init__()
        self.cfg = cfg
        self.values: HudValues | None = None
        self.stale = False
        self.setMinimumHeight(154)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Capacitor energy, potential power, and measured converter current bars")

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        del event
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        c, v = self.cfg, self.values
        p.translate(c.padding, 0)
        width = max(1.0, self.width() - 2 * c.padding)
        g = bar_geometry(width, v.fraction if v else 0, v.potential_w if v else None,
                         v.current_a if v else 0, c)
        text = self.palette().color(QtGui.QPalette.ColorRole.Text)
        track = self.palette().color(QtGui.QPalette.ColorRole.Mid)
        if self.stale:
            p.setOpacity(0.40)

        def rect(x: float, y: float, w: float, h: float, color: QtGui.QColor | str) -> None:
            p.fillRect(QtCore.QRectF(x, y, w, h), QtGui.QColor(color))

        def label(x: float, y: float, s: str) -> None:
            p.setPen(text)
            w = p.fontMetrics().horizontalAdvance(s) + 8
            p.drawText(QtCore.QRectF(x - w / 2, y, w, 22), QtCore.Qt.AlignmentFlag.AlignCenter, s)

        y = 12.0
        rect(g["origin"], y, g["span"], c.energy_height, track)
        if v:
            rect(g["origin"], y, g["tip"] - g["origin"], c.energy_height, c.energy_color)
            if v.potential_w is not None:
                rect(g["power_left"], y, g["power_width"], c.energy_height,
                     c.charge_color if v.potential_w >= 0 else c.discharge_color)
                if g["power_width"] > 22:
                    p.setPen(QtGui.QColor("#18222C"))
                    p.drawText(QtCore.QRectF(g["power_left"], y, g["power_width"], c.energy_height),
                               QtCore.Qt.AlignmentFlag.AlignCenter, "→" if v.potential_w >= 0 else "←")
            rect(g["tip"] - 1, y - 6, 2, c.energy_height + 12, text)
        ticks = (0, .25, .5, .75, 1) if width >= 500 else (0, 1)
        for fraction in ticks:
            x = g["origin"] + fraction * g["span"]
            if fraction in (0, 1):
                rect(x, y - 4, 1, c.energy_height + 8, text)
            label(x, y + c.energy_height + 8, f"{fraction:.0%}")
        y = 112.0
        rect(g["origin"], y, g["span"], c.current_height, track)
        if v:
            rect(g["current_left"], y, g["current_width"], c.current_height,
                 c.charge_color if v.current_a >= 0 else c.discharge_color)
        rect(g["zero"] - 1, y - 5, 2, c.current_height + 10, text)
        for x, s in ((g["origin"], f"−{c.current_full_scale_a:g} A"), (g["zero"], "0 A"),
                     (g["origin"] + g["span"], f"+{c.current_full_scale_a:g} A")):
            label(x, y + c.current_height + 9, s)
        p.end()


class HudPage(QtWidgets.QScrollArea):
    def __init__(self, demo: bool = False, cfg: HudConfig = HUD_CONFIG) -> None:
        super().__init__()
        self.cfg, self.demo = cfg, demo
        self.averager = HudAverager(cfg.average_samples)
        self.pending_values: HudValues | None = None
        self.received_at: float | None = None
        self.wireless = False
        self.sample: dict[str, int] | None = None
        self.context = {}
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        body = QtWidgets.QWidget()
        self.setWidget(body)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(cfg.padding, 12, cfg.padding, 12)
        layout.setSpacing(8)
        header = QtWidgets.QHBoxLayout()
        header.addStretch(1)
        self.quality = QtWidgets.QLabel()
        self.quality.setWordWrap(True)
        header.addWidget(self.quality)
        layout.addLayout(header)
        self.bars = PowerBars(cfg)
        layout.addWidget(self.bars)
        self.monitor = BoardInstruments()
        layout.addWidget(self.monitor, 1)
        self.refresh_quality()

    def set_transport_context(self, context):
        # Cached metadata only; enumeration and HTTP requests never run here.
        self.context = context

    def reset(self) -> None:
        self.sample = None
        self.averager.reset()
        self.pending_values = None
        self.received_at = None
        self.bars.values = None
        self.refresh_quality()

    def accumulate_sample(self, sample: dict[str, int], received_at: float | None = None) -> None:
        """Add every sample to the existing energy/current average; no drawing."""
        self.sample = sample.copy()
        self.received_at = time.monotonic() if received_at is None else received_at
        self.pending_values = hud_values(sample, self.cfg, self.averager.add(sample))

    def set_sample(self, sample: dict[str, int], received_at: float | None = None,
                   already_accumulated: bool = False) -> None:
        if not already_accumulated:
            self.accumulate_sample(sample, received_at)
        elif self.pending_values is None:
            raise ValueError("No accumulated HUD sample is available")
        else:
            self.sample = sample.copy()
            if received_at is not None:
                self.received_at = received_at
        v = self.pending_values
        assert v is not None
        self.bars.values = v
        self.refresh_quality()

    def refresh_quality(self, now: float | None = None, link_down: bool = False) -> None:
        # One render cadence for the existing bars and all board instruments.
        now = time.monotonic() if now is None else now
        stale = link_down or (self.received_at is not None and now - self.received_at >= self.cfg.stale_after_s)
        if self.wireless and self.context.get('queue_age_ms', 0) >= 1500:
            stale = True
        prefix = "DEMO · " if self.demo else ""
        self.quality.setText(prefix + ("Waiting for data" if self.received_at is None else
                                      "STALE" if stale else "LIVE · WI-FI" if self.wireless else "LIVE"))
        self.quality.setToolTip("ESP timing; delivery age unknown. The ESP reports its own queue age. "
                               "Hover or click a gauge/light for details; arrow keys + Enter work too.")
        self.bars.stale = stale
        self.monitor.set_frame(self.sample, self.pending_values,
                               self.received_at is not None and not stale, self.context, now)
        self.bars.update()
        self.monitor.update()
