"""Local-only wire/UI/checkpoint transactions; no hardware or real commands."""
import argparse,csv,os,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard,T2_FIELDS,T4_FIELDS,REMOVED_REFEREE_FIELDS,demo_sample,parse_t1
from readonly_diagnostics import parse_d1
from wireless import WirelessRecord
from session_capture import export_telemetry
from board_calibration import parse_status

def sample():
    s={f.name:0 for f in T4_FIELDS};s.update(demo_sample(10))
    s.update(controller_ms=1000,learn_flags=2048|256|512|64,algo=2,feedback=1,uvlo=1,
             swen_out=0,pi_trim_mW=-3250,pi_z_mW=1250,held_budget_mW=80000,can_link=1)
    return s
def status(flags=2048|256|512,generation=3,locks=0):
    return f'Local-only mode/feedback/flags/checkpoint: 2/1/0x{flags:X}/{generation}\r\nLocal lock mask: {locks}\r\npi_trim_W=-3.250000\r\n'
class Reader:
    def __init__(self):self.commands=[]
    def submit_command(self,c):self.commands.append(c)
    def stop(self):pass
    def join(self,**kwargs):pass
class LocalOnlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def window(self):
        args=argparse.Namespace(demo=False,transport='udp',baud=115200,udp_port=14551,port=None,exit_after=None,packet_timeout=3)
        return Dashboard(args)
    def test_t4_and_d2_are_versioned_and_strict(self):
        s=sample();wire='T4,'+','.join(str(s[f.name]) for f in T4_FIELDS)
        parsed=parse_t1(wire)
        self.assertEqual(len(T4_FIELDS),83);self.assertEqual(parsed['power_model_revision'],4)
        self.assertFalse(REMOVED_REFEREE_FIELDS.intersection(parsed))
        self.assertEqual(parse_t1(WirelessRecord.parse('W1,1,100,200,0,'+wire).telemetry),parsed)
        d='D2,1000,12345678,003A000E35354B1332303432,40000000'
        self.assertEqual(parse_d1(d)['diagnostic_revision'],2)
        self.assertEqual(WirelessRecord.parse('W1,1,100,200,0,'+d).telemetry,d)
        for bad in (d+',0',d.replace('1000','-1'),d.replace('12345678','INVALID'),d.replace('1000','4294967296')):
            with self.assertRaises(ValueError):parse_d1(bad)
        with self.assertRaises(ValueError):parse_t1(wire+',0')
    def test_local_only_ui_export_and_split_ingress(self):
        w=self.window()
        try:
            s=sample();wire='T4,'+','.join(str(s[f.name]) for f in T4_FIELDS)+'\n'
            raw=wire.encode();w.consume_packet(raw[:37],None);parsed=w.consume_packet(raw[37:],None)
            w.consume_sample(parsed)
            self.assertIn('removed',w.adaptive.summary.text())
            self.assertEqual(w.adaptive.values['pi'].text(),'-3.25 / +1.25 W')
            self.assertIn('-3.250 W',w.lt8708.pi_summary.text())
            self.assertTrue(w.adaptive.graph.isHidden())
            self.assertFalse(w.adaptive.save_local.isEnabled());self.assertFalse(w.adaptive.load_local.isEnabled())
            self.assertFalse(REMOVED_REFEREE_FIELDS.intersection(w.numeric_cards))
            with tempfile.TemporaryDirectory() as folder:
                export_telemetry(Path(folder),[dict(sample=parsed,time_s=1.,receipt_s=2.,epoch=0)],[f.name for f in T2_FIELDS])
                with (Path(folder)/'telemetry.csv').open() as file:row=next(csv.DictReader(file))
                self.assertEqual(row['power_model_revision'],'4');self.assertEqual(row['gain_p_ppm'],'')
                self.assertEqual(row['pi_trim_mW'],'-3250')
            w.adaptive.set_diagnostics(parse_d1('D2,1000,12345678,003A000E35354B1332303432,40000000'),time.monotonic())
            self.assertIn('identity',w.adaptive.evidence.text())
        finally:w.close()
    def test_local_checkpoint_reset_never_sends_removed_map_command(self):
        w=self.window();reader=Reader();w.reader=reader
        try:
            s=sample();s['power_model_revision']=4;w.consume_sample(s)
            c=w.board_calibration
            with patch.object(w,'usb_calibration_available',return_value=True),patch.object(w,'poll_events'),patch.object(c,'_serial',return_value='test-board'):
                c.start('reset');self.assertEqual(reader.commands[-1],'learn status')
                c.handle_result('learn status',status(locks=3),None)
                self.assertEqual(reader.commands[-1],'learn reset')
                c.handle_result('learn reset','ok: local-model reset queued',None)
                c.handle_result('learn status',status(),None)
                self.assertEqual(reader.commands[-1],'learn save')
                c.handle_result('learn save','queued: checkpoint',None)
                c.handle_result('learn status',status(generation=4),None)
                self.assertEqual(reader.commands[-1],'learn save')
                c.handle_result('learn save','queued: checkpoint',None)
                c.handle_result('learn status',status(generation=5),None)
                self.assertFalse(c.busy)
                self.assertFalse(any(x.startswith('learn set') for x in reader.commands))
                self.assertEqual(parse_status(status())['generation'],3)
        finally:w.reader=None;w.close()
if __name__=='__main__':unittest.main()
