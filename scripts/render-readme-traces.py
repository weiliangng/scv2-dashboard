"""Capture real dashboard widgets using saved ingress; no device or simulator I/O.

Example: .venv/Scripts/python.exe scripts/render-readme-traces.py --session
sessions/scv2-20261224-233845-918574 --start 150 --seconds 29
"""
import argparse
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard, NewlineStreamParser, parse_t1
from readonly_diagnostics import parse_d1
from lt8708_debug import parse_l1
from wireless import WirelessRecord


def recorded_lines(path, start, end):
    parser = NewlineStreamParser()
    with path.open(encoding='utf-8') as file:
        for line in file:
            item = json.loads(line)
            if item['time_s'] > end:
                break
            if 'event' in item:
                if item['event'] in ('connect', 'disconnect', 'tcp_session'):
                    parser = NewlineStreamParser()
                continue
            # Prime the parser before start, preserving real chunk boundaries.
            records = parser.feed(base64.b64decode(item['raw_b64'], validate=True))
            if item['time_s'] < start:
                continue
            for raw in records:
                yield item['time_s'], item['source'], raw


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--session', type=Path, required=True)
    ap.add_argument('--start', type=float, default=150)
    ap.add_argument('--seconds', type=float, default=29)
    ap.add_argument('--output', type=Path, default=ROOT/'docs/images')
    args = ap.parse_args()
    if not 0 < args.seconds < 30:
        ap.error('--seconds must be between 0 and 30 for one graph sweep')
    ingress = args.session/'ingress.jsonl'
    metadata = json.loads((args.session/'session.json').read_text(encoding='utf-8'))
    if not metadata.get('complete'):
        ap.error('Use a closed recording so the documented input hash is stable')
    end = args.start+args.seconds
    records = list(recorded_lines(ingress, args.start, end))
    if not records:
        ap.error('No recorded data in the requested interval')
    args.output.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle('Fusion')
    samples = []
    prefixes = Counter()
    build_tags = set()
    with tempfile.TemporaryDirectory() as temporary, \
         patch('setup_backend.data_root', return_value=Path(temporary)), \
         patch('serial.tools.list_ports.comports', return_value=[]):
        w = Dashboard(argparse.Namespace(demo=False, transport='tcp' if records[0][1]=='tcp' else 'serial', baud=115200,
            port=None, tcp_host='192.168.4.1', tcp_port=8881,
            packet_timeout=3, exit_after=None))
        w.poll_timer.stop(); w.graph_timer.stop(); w.capture_timer.stop(); w.setup.timer.stop()
        banner = QtWidgets.QLabel()
        banner.setStyleSheet('background:#eaf2ff;color:#163a63;padding:7px;font-size:14px;font-weight:600')
        w.centralWidget().layout().insertWidget(0, banner)
        w.resize(1440, 1080)
        try:
            # Move the receipt clock by one constant only. UART values, spacing,
            # W1 capture clocks and sequence gaps are not modified or interpolated.
            anchor = time.monotonic()
            latest = None
            for stamp, source, raw in records:
                payload = raw.decode('ascii')
                if source == 'tcp':
                    payload = WirelessRecord.parse(payload).telemetry
                prefix = payload.split(',')[0]
                prefixes[prefix] += 1
                diagnostic = parse_d1(payload)
                if diagnostic:
                    build_tags.add(diagnostic['build_tag'])
                if prefix == 'L1':
                    assert parse_l1(payload) is not None
                sample = parse_t1(payload)
                if sample:
                    samples.append((stamp, sample))
                decoded = w.consume_packet(raw+b'\n', None, wireless=source=='tcp',
                                           received_at=anchor+stamp-records[-1][0])
                if decoded is not None:
                    latest = decoded
            if latest is None:
                raise ValueError('Trace interval has no supported measurement records')
            w.consume_sample(latest, record_history=False, hud_already_accumulated=True)
            assert w.reader is None and w.setup.job is None
            frames = {}
            readouts = w.tabs.widget(next(i for i in range(w.tabs.count()) if w.tabs.tabText(i)=='Readouts'))
            for name, page in (('HUD',w.hud_page), ('Graphs',w.graphs_page), ('Readouts',readouts)):
                banner.setText(f'{name} | Recorded telemetry playback | No live connection')
                w.tabs.setCurrentWidget(page)
                w.show(); app.processEvents()
                w.refresh_graphs(force=True)
                # Re-anchor only display freshness after CPU-time ingestion/rendering.
                w.hud_page.received_at = time.monotonic()
                w.hud_page.refresh_quality()
                w.hud_page.quality.setText('RECORDED TRACE PLAYBACK — no live connection')
                w.hud_page.quality.setStyleSheet('color:#1d4ed8;font-weight:700')
                w.connection.setText('RECORDED TRACE PLAYBACK — no device connected')
                w.packet_status.setText(f'{len(samples):,} recorded measurements')
                w.packet_status.setStyleSheet('color:#1d4ed8;font-weight:700')
                span = samples[-1][0]-samples[0][0]
                w.data_rate.setText(f'Recorded: {(len(samples)-1)/span:.1f} Hz')
                w.capture_status.setText(f'{args.session.name} | recorded {args.start:g}–{end:g} s | No capture running')
                w.connect_button.setEnabled(False)
                app.processEvents()
                filename = name.lower()+'-trace-playback.png'
                assert w.grab().save(str(args.output/filename))
                frames[name] = filename
            gaps = sum(max(0, ((b[1]['seq']-a[1]['seq']) & 0xffffffff)-1)
                       for a,b in zip(samples,samples[1:]))
            report = {
                'kind':'real recorded telemetry rendered in production Qt widgets',
                'synthetic':False, 'hardware_access':False,
                'session':args.session.name, 'source':records[0][1],
                'ingress_sha256':hashlib.sha256(ingress.read_bytes()).hexdigest(),
                'dashboard_commit':subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip(),
                'dashboard_worktree_dirty':bool(subprocess.check_output(['git','-C',str(ROOT),'status','--porcelain'],text=True).strip()),
                'dashboard_source_sha256':{str(path.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(path.read_bytes()).hexdigest()
                                           for path in sorted((ROOT/'src').glob('*.py'))},
                'requested_interval_s':[args.start,end],
                'actual_interval_s':[samples[0][0],samples[-1][0]],
                'measurement_count':len(samples), 'sequence_range':[samples[0][1]['seq'],samples[-1][1]['seq']],
                'sequence_gaps':gaps, 'record_types':dict(prefixes),
                'reported_build_tags':sorted(build_tags), 'images':frames,
                'last_reported_values':{key:latest[key] for key in (
                    'vc_mV','vb_mV','il_mA','io_mA','pset_W','held_budget_mW',
                    'decision','feedback','can_p','can_e','swen_req','swen_out','adc_hz') if key in latest},
                'notes':'Documentation-only page/playback banner. No field values changed. Original receipt intervals retained; absolute receipt clock shifted for display freshness. No playback feature added to the released app.'}
            (args.output/'trace-playback-provenance.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
            print(json.dumps(report,indent=2))
        finally:
            w.close(); app.processEvents()


if __name__=='__main__':
    main()
