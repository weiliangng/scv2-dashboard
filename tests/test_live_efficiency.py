"""Live rendering stays bounded while the upstream log preserves complete records."""
import argparse
import csv
from collections import deque
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard,T2_FIELDS,parse_t1,NewlineStreamParser
from test_adaptive_page import sample
from lab_core import SessionRecorder,decode_session,iter_decoded_session,export_telemetry
from wireless import WirelessRecord,WirelessTimeline


def wire(s):return ('T2,'+','.join(str(s[f.name]) for f in T2_FIELDS)+'\n').encode()


class LiveEfficiencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def window(self):
        return Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='udp',baud=115200,
            port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3))

    def test_snapshot_is_complete_prefix_and_recording_continues(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);r=SessionRecorder();r.start(root/'live',{})
            try:
                s=sample();s.update(seq=100,adc_iload=2101,adc_vbus=2502,adc_vcap=2703)
                r.record('serial',wire(s))
                first=r.snapshot(root/'first')
                self.assertTrue(r.active)
                s['seq']=101;r.record('serial',wire(s))
                second=r.snapshot(root/'second')
                for folder,count in ((first,1),(second,2)):
                    _,decoded,errors=decode_session(folder,parse_t1,NewlineStreamParser,WirelessRecord,WirelessTimeline)
                    self.assertEqual((len(decoded),errors),(count,0))
                    export_telemetry(folder,iter(decoded),[f.name for f in T2_FIELDS])
                    with (folder/'telemetry.csv').open() as f:rows=list(csv.DictReader(f))
                    self.assertEqual(rows[0]['adc_iload'],'2101')
                    self.assertEqual(rows[0]['adc_vbus'],'2502')
                    self.assertEqual(rows[0]['adc_vcap'],'2703')
                    self.assertTrue(all(f.name in rows[0] for f in T2_FIELDS))
            finally:r.stop()

    def test_export_uses_full_capture_not_live_display_buffer(self):
        with tempfile.TemporaryDirectory() as temp:
            w=self.window()
            try:
                root=Path(temp);w.lab.recorder.start(root/'session',{})
                for k in range(100):
                    s=sample();s['seq']=k;w.lab.recorder.record('serial',wire(s))
                w.lab.rows=deque([{'time_s':99}],maxlen=1)
                errors=[];w.lab.warn=errors.append
                with patch('lab_page.QtWidgets.QFileDialog.getExistingDirectory',return_value=temp):w.lab.export()
                self.assertFalse(errors,errors);self.assertTrue(w.lab.recorder.active)
                out=next(root.glob('analysis-*'))
                with (out/'telemetry.csv').open() as f:rows=list(csv.DictReader(f))
                self.assertEqual(len(rows),100)
                self.assertEqual([int(r['seq']) for r in rows],list(range(100)))
                self.assertTrue((out/'raw_session/ingress.jsonl').exists())
                self.assertTrue((out/'export_info.json').exists())
            finally:w.close();self.app.processEvents()

    def test_hidden_lab_does_not_rebuild_plots(self):
        w=self.window()
        try:
            lab=w.lab;lab.rows.extend({'time_s':k*.01,'energy_J':30} for k in range(30000));lab.dirty=True
            with patch.object(lab.curves['energy_J'],'setData') as draw:
                lab.tick();draw.assert_not_called()
            self.assertTrue(lab.dirty)
        finally:w.close();self.app.processEvents()

    def test_live_plot_only_updates_visible_page_and_recent_window(self):
        w=self.window()
        try:
            w.live_plots.setChecked(True);w.tabs.setCurrentWidget(w.lab);w.show();self.app.processEvents()
            lab=w.lab;lab.rows.extend({'time_s':k*.01,'energy_J':30,'load_W':k%20} for k in range(30000));lab.dirty=True
            with patch.object(lab.curves['gain_pos'],'setData') as hidden:
                lab.tick();hidden.assert_not_called()
            original=lab.curves['energy_J'].getOriginalDataset()[0]
            self.assertLessEqual(len(original),6001)
            self.assertGreaterEqual(original[-1]-original[0],59.9)
            self.assertLessEqual(original[-1]-original[0],60.01)
        finally:w.close();self.app.processEvents()

    def test_adaptive_ingest_does_not_draw_per_sample(self):
        w=self.window()
        try:
            page=w.adaptive
            with patch.object(page.curves['gain_p_ppm'],'setData') as draw:
                for k in range(100):
                    s=sample();s['controller_ms']=k*10;page.set_sample(s)
                page.render_plots();draw.assert_not_called()
                self.assertEqual(len(page.history),100)
                w.live_plots.setChecked(True);w.tabs.setCurrentWidget(w.setup);w.setup.stages.setCurrentRow(4);w.show();self.app.processEvents()
                page.dirty=True;draw.reset_mock();page.render_plots();self.assertEqual(draw.call_count,1)
                page.render_plots();self.assertEqual(draw.call_count,1)
        finally:w.close();self.app.processEvents()

    def test_visible_live_plots_start_paused_and_refresh_explicitly(self):
        w=self.window()
        try:
            self.assertFalse(w.live_plots.isChecked())
            w.tabs.setCurrentWidget(w.lab);w.show();self.app.processEvents()
            w.lab.rows.append({'time_s':1,'energy_J':30});w.lab.dirty=True
            with patch.object(w.lab.curves['energy_J'],'setData') as draw:
                w.lab.tick();draw.assert_not_called()
                w.refresh_visible_plots();draw.assert_called_once()
        finally:w.close();self.app.processEvents()

    def test_connected_counters_fit_1280_width(self):
        w=self.window()
        try:
            w.transport_combo.setCurrentIndex(w.transport_combo.findData('serial'))
            w.port_combo.addItem('COM4 - USB Serial Device');w.port_combo.setCurrentIndex(w.port_combo.count()-1)
            w.connection.setText('Live - gaps: 123456 | Telemetry sequence: 123456789')
            w.packet_status.setText('Receiving: 123456789 packets')
            w.data_rate.setText('Data: 100 Hz | UI: 250 ms | Host discarded: 123456')
            w.resize(1280,800);w.show();self.app.processEvents()
            self.assertEqual(w.width(),1280)
        finally:w.close();self.app.processEvents()


if __name__=='__main__':unittest.main()
