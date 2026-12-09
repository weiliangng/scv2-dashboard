"""Interactive drag-and-drop editor for PCB trace & leader-line coordinates.

Run from repo root:
    .\.venv\Scripts\python.exe scripts\edit_pcb_traces.py
"""
from pathlib import Path
import sys

from PySide6 import QtCore, QtGui, QtWidgets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from board_hud import BoardInstruments, pcb_trace_points  # noqa: E402


COLORS = {
    "cap": QtGui.QColor("#facc15"),
    "load": QtGui.QColor("#fb7185"),
    "bat": QtGui.QColor("#38bdf8"),
    "esp": QtGui.QColor("#4ade80"),
    "usb": QtGui.QColor("#fbbf24"),
    "can": QtGui.QColor("#22d3ee"),
    "uart": QtGui.QColor("#c084fc"),
}


class TraceEditorCanvas(QtWidgets.QWidget):
    def __init__(self, on_change):
        super().__init__()
        self.on_change = on_change
        self.setMinimumSize(1040, 480)
        self.pixmap = QtGui.QPixmap(str(ROOT / "assets" / "system-wiring.png"))
        self.traces = {
            k: [[round(nx * 3120, 1), round(ny * 1400, 1)] for nx, ny in pts]
            for k, pts in pcb_trace_points.items()
        }
        self.leaders = [
            (k, [[float(x), float(y)] for x, y in pts])
            for k, pts in BoardInstruments.LEADERS
        ]
        self.drag = None  # ('trace'|'leader', key_or_idx, pt_idx)
        self.hover = None
        self.setMouseTracking(True)

    def _board_rect(self):
        pad = 12
        space = QtCore.QRectF(pad, pad, self.width() - 2 * pad, self.height() - 2 * pad)
        size = self.pixmap.size().scaled(space.size().toSize(), QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        return QtCore.QRectF(space.center().x() - size.width() / 2, space.center().y() - size.height() / 2, size.width(), size.height())

    def _to_screen(self, b, cx, cy):
        return QtCore.QPointF(b.x() + (cx / 3120.0) * b.width(), b.y() + (cy / 1400.0) * b.height())

    def _to_canvas(self, b, pos):
        cx = max(0.0, min(3120.0, (pos.x() - b.x()) / max(1.0, b.width()) * 3120.0))
        cy = max(0.0, min(1400.0, (pos.y() - b.y()) / max(1.0, b.height()) * 1400.0))
        return round(cx, 1), round(cy, 1)

    def _hit(self, b, pos):
        best = None
        best_d = 12.0
        for k, pts in self.traces.items():
            for i, (cx, cy) in enumerate(pts):
                d = QtCore.QLineF(pos, self._to_screen(b, cx, cy)).length()
                if d < best_d:
                    best_d = d
                    best = ("trace", k, i)
        for li, (k, pts) in enumerate(self.leaders):
            for i, (cx, cy) in enumerate(pts):
                d = QtCore.QLineF(pos, self._to_screen(b, cx, cy)).length()
                if d < best_d:
                    best_d = d
                    best = ("leader", li, i)
        return best

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.drag = self._hit(self._board_rect(), event.position())
            self.update()

    def mouseMoveEvent(self, event):
        b = self._board_rect()
        if self.drag:
            kind, key, idx = self.drag
            cx, cy = self._to_canvas(b, event.position())
            if kind == "trace":
                self.traces[key][idx] = [cx, cy]
            else:
                self.leaders[key][1][idx] = [cx, cy]
            self.on_change()
            self.update()
        else:
            h = self._hit(b, event.position())
            if h != self.hover:
                self.hover = h
                self.update()

    def mouseReleaseEvent(self, event):
        if self.drag:
            self.drag = None
            self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor("#111722"))
        b = self._board_rect()
        p.drawPixmap(b.toRect(), self.pixmap)

        for k, pts in self.traces.items():
            c = COLORS[k]
            poly = QtGui.QPolygonF([self._to_screen(b, x, y) for x, y in pts])
            p.setPen(QtGui.QPen(c, 2.2))
            p.drawPolyline(poly)
            for i, (x, y) in enumerate(pts):
                pt = self._to_screen(b, x, y)
                active = self.drag == ("trace", k, i) or self.hover == ("trace", k, i)
                p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), 1.5))
                p.setBrush(QtGui.QColor("#ffffff") if active else c)
                p.drawEllipse(pt, 6.0 if active else 4.5, 6.0 if active else 4.5)

        for li, (k, pts) in enumerate(self.leaders):
            c = COLORS.get(k, QtGui.QColor("#94a3b8"))
            poly = QtGui.QPolygonF([self._to_screen(b, x, y) for x, y in pts])
            p.setPen(QtGui.QPen(c, 1.8, QtCore.Qt.PenStyle.DashLine))
            p.drawPolyline(poly)
            for i, (x, y) in enumerate(pts):
                pt = self._to_screen(b, x, y)
                active = self.drag == ("leader", li, i) or self.hover == ("leader", li, i)
                p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), 1.5))
                p.setBrush(QtGui.QColor("#ffffff") if active else c)
                p.drawEllipse(pt, 5.5 if active else 4.0, 5.5 if active else 4.0)


class TraceEditorWindow(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SCV2 PCB Trace & Leader Coordinate Editor")
        self.resize(1280, 760)
        layout = QtWidgets.QVBoxLayout(self)
        self.canvas = TraceEditorCanvas(self.refresh_output)
        layout.addWidget(self.canvas, 1)

        bar = QtWidgets.QHBoxLayout()
        hint = QtWidgets.QLabel("Drag any dot to adjust coordinates (3120x1400 canvas). Copy snippet into src/board_hud.py.")
        bar.addWidget(hint, 1)
        copy_btn = QtWidgets.QPushButton("Copy Python Snippets")
        copy_btn.clicked.connect(self.copy_snippets)
        bar.addWidget(copy_btn)
        layout.addLayout(bar)

        self.out = QtWidgets.QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setMaximumHeight(150)
        layout.addWidget(self.out)
        self.refresh_output()

    def build_snippets(self):
        lines = ["pcb_trace_points={"]
        for k, pts in self.canvas.traces.items():
            coords = ",".join(f"({x:.1f}/3120,{y:.1f}/1400)" for x, y in pts)
            lines.append(f"    '{k}': ({coords}),")
        lines.append("}")
        lines.append("")
        lines.append("LEADERS=(")
        for k, pts in self.canvas.leaders:
            coords = ",".join(f"({round(x)},{round(y)})" for x, y in pts)
            lines.append(f"    ('{k}', ({coords})),")
        lines.append(")")
        return "\n".join(lines)

    def refresh_output(self):
        self.out.setPlainText(self.build_snippets())

    def copy_snippets(self):
        QtWidgets.QApplication.clipboard().setText(self.build_snippets())


def main():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    w = TraceEditorWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
