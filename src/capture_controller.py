"""Live recording and export controls, independent of controller simulation."""
from collections import deque
from datetime import datetime
import json
from pathlib import Path
import sys

from PySide6 import QtWidgets
from session_capture import SessionRecorder, iter_decoded_session, export_telemetry
from wireless import WirelessRecord, WirelessTimeline


class CaptureController:
    def __init__(self, dashboard):
        self.dashboard = dashboard
        self.recorder = SessionRecorder()
        self.recent = deque(maxlen=6000)
        self.export_note = ''

    def warn(self, error):
        QtWidgets.QMessageBox.warning(self.dashboard, 'Telemetry recording', str(error))

    def start(self, parent, endpoint):
        name = 'scv2-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.recorder.start(Path(parent)/name, {
            'source': self.dashboard.transport_combo.currentData(), 'endpoint': endpoint,
            'label': 'robot', 'capture': 'full ingress',
            'timing': 'W1 capture clock when present; otherwise host receive clock'})
        self.recent.clear()
        self.export_note = ''

    def begin_live_capture(self, endpoint):
        root = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1]
        self.start(root/'sessions', endpoint)

    def record(self):
        if self.dashboard.reader is None or self.dashboard.args.demo:
            self.warn('Connect a real telemetry source first.')
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(self.dashboard, 'Choose parent folder for a new session')
        if not directory:
            return
        endpoint = (f'{self.dashboard.tcp_host.text()}:{self.dashboard.tcp_port.value()}' if self.dashboard.using_tcp()
                    else f'UDP :{self.dashboard.udp_port.value()}' if self.dashboard.using_udp()
                    else self.dashboard.selected_port())
        try:
            self.start(directory, endpoint)
        except (OSError, ValueError) as exc:
            self.warn(exc)
        self.dashboard.refresh_capture_status()

    def stop_record(self):
        self.recorder.stop()
        self.dashboard.refresh_capture_status()

    def live_sample(self, sample, timestamp, epoch=None):
        if not self.dashboard.args.demo and not self.recorder.active:
            self.recent.append({'time_s': timestamp, 'receipt_s': timestamp,
                                'epoch': epoch, 'source': 'live', 'sample': dict(sample)})

    def export(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(self.dashboard, 'Choose export parent folder')
        if not directory:
            return
        try:
            module = sys.modules[self.dashboard.__class__.__module__]
            out = Path(directory)/('analysis-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
            out.mkdir()
            stats = {}
            capture_meta = None
            if hasattr(self.recorder, 'path'):
                snapshot = self.recorder.snapshot(out/'raw_session')
                capture_meta = json.loads((snapshot/'session.json').read_text(encoding='utf-8'))
                records = iter_decoded_session(snapshot, module.parse_t1, module.NewlineStreamParser,
                                               WirelessRecord, WirelessTimeline, stats)
                source = 'full ingress snapshot'
            else:
                records = iter(self.recent)
                source = 'bounded fallback; connect a source for full capture'
            stats.update(export_telemetry(out, records, [f.name for f in module.T2_FIELDS]))
            stats.update(source=source, capture=capture_meta)
            (out/'export_info.json').write_text(json.dumps(stats, indent=2), encoding='utf-8')
            self.export_note = f"Exported {stats['samples']:,} samples to {out}"
            self.dashboard.refresh_capture_status()
        except (ValueError, OSError, TypeError) as exc:
            self.warn(exc)

    def shutdown(self):
        self.recorder.stop()
