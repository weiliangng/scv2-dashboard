import argparse
import os
from pathlib import Path
import sys
import time
import unittest
import tempfile
import csv
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from lt8708_debug import FIELDS, parse_l1, Lt8708Page
from scv2_dashboard import Dashboard, T2_FIELDS, parse_t1, demo_sample
from wireless import WirelessRecord
from board_calibration import document, validate_document

def fixture(d=1):
    x={k:0 for k in FIELDS};x.update(controller_ms=2000,direction=d,status=4,locked=1,
        sigma_uA=50000,bias_uA=-10000,huber_rate_ppm=20000,lock_fail=0,sample_ms=1990,
        r1_ppm=940000,r2_ppm=1070000,ff_trim_mcount=-2147483648)
    return 'L1,'+','.join(str(x[k]) for k in FIELDS)

class LocalDebugTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_strict_parser_and_stale_state(self):
        x=parse_l1(fixture());self.assertEqual(x['bias_uA'],-10000)
        for bad in (fixture()+',0',fixture().replace('L1,2000,1','L1,2000,2'),
                    fixture().replace('L1,2000','L1,-1'),fixture().replace('50000','nan')):
            with self.assertRaises(ValueError):parse_l1(bad)
        page=Lt8708Page();page.set_diagnostics(x,time.monotonic()-4)
        self.assertIn('STALE',page.summary.text());page.clear();self.assertFalse(page.samples);page.close()
    def test_new_schema_is_explicit_and_old_schema_unchanged(self):
        x={f.name:0 for f in T2_FIELDS};x.update(demo_sample(1));x['learn_flags']=1024
        line=','.join(str(x[f.name]) for f in T2_FIELDS)
        self.assertEqual(parse_t1('T2,'+line),x)
        self.assertEqual(parse_t1('T3,'+line)['power_model_revision'],3)
        for wire in ('T3,'+line,fixture()):
            self.assertEqual(WirelessRecord.parse('W1,1,100,200,0,'+wire).telemetry,wire)
    def test_usb_and_wireless_diagnostics_do_not_count_as_measurements(self):
        args=argparse.Namespace(demo=False,transport='tcp',baud=115200,udp_port=14551,port=None,exit_after=None,packet_timeout=3)
        w=Dashboard(args)
        try:
            payload=('W1,1,100,200,0,'+fixture()+'\n').encode()
            w.consume_packet(payload[:23],None,wireless=True,received_at=10)
            w.consume_packet(payload[23:],None,wireless=True,received_at=10)
            self.assertIn(1,w.lt8708.samples);self.assertEqual(len(w.graph_history),0)
            self.assertEqual(len(w.data_sample_times),0)
        finally:w.close()
    def test_export_preserves_power_model_identity(self):
        from session_capture import export_telemetry
        s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1));s['power_model_revision']=3
        with tempfile.TemporaryDirectory() as folder:
            export_telemetry(Path(folder),[dict(sample=s,time_s=1.,receipt_s=2.,epoch=0)],[f.name for f in T2_FIELDS])
            with (Path(folder)/'telemetry.csv').open() as file:
                self.assertEqual(next(csv.DictReader(file))['power_model_revision'],'3')
            with (Path(folder)/'measurements.csv').open() as file:
                self.assertEqual(next(csv.DictReader(file))['reported_power_model_revision'],'3')
    def test_file_maps_cannot_cross_power_model_generations(self):
        base={'map':dict(gain_charge=1.,offset_charge_A=0.,gain_discharge=1.,offset_discharge_A=0.),
              'coefficients':dict(A_INP=2700.,B_INP=-125.,A_INN=2800.,B_INN=125.),
              'flags':0,'generation':1,'counts':(1,1,1,1)}
        old=document(base,'board');new={**base,'flags':1024}
        with self.assertRaisesRegex(ValueError,'model differs'):validate_document(old,'board',new)
        self.assertEqual(validate_document(document(new,'board'),'board',new),new['map'])

if __name__=='__main__':unittest.main()
