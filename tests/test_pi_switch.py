import argparse
import os
from pathlib import Path
import sys
import unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard,SerialReader,T2_FIELDS,demo_sample

class PiSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_commands_and_board_reported_state(self):
        w=Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='serial',baud=115200,port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3))
        try:
            p=w.adaptive;s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1));s.update(learn_flags=768,algo=2,controller_ms=10)
            w.consume_sample(s)
            self.assertFalse(p.pi_button.isEnabled())
            reader=SerialReader('TEST',115200,True,w.events);commands=[];reader.submit_command=commands.append
            w.reader=reader;w.serial_connected=True;w.auto_telemetry.setChecked(True);w.update_transport_controls()
            self.assertTrue(p.pi_button.isEnabled());p.pi_button.click()
            self.assertEqual(commands,['learn pi off']);self.assertTrue(w.cli_busy)
            self.assertIn('PI ON',p.pi_button.text());self.assertFalse(p.pi_button.isEnabled())
            w.events.put(('command_result','learn pi off','queued',None));w.poll_events()
            self.assertIn('PI ON',p.pi_button.text())
            s.update(learn_flags=256,controller_ms=20);w.consume_sample(s)
            self.assertIn('PI OFF',p.pi_button.text());p.pi_button.click()
            self.assertEqual(commands[-1],'learn pi on')
            w.cli_busy=False;s['learn_flags']=0;w.consume_sample(s);w.update_transport_controls()
            self.assertFalse(p.pi_button.isEnabled())
            s['learn_flags']=768;w.consume_sample(s);w.board_calibration.pending={};w.update_transport_controls()
            self.assertFalse(p.pi_button.isEnabled());w.board_calibration.pending=None
            p.sample_at-=3;p._update_actions();self.assertFalse(p.pi_button.isEnabled())
            s.update(learn_flags=768,controller_ms=40);w.consume_sample(s);w.update_transport_controls()
            self.assertTrue(p.pi_button.isEnabled());p.pi_button.click()
            self.assertEqual(commands[-1],'learn pi off')
            w.events.put(('command_result','learn pi off','','timed out'));w.poll_events()
            self.assertIn('PI ON',p.pi_button.text());self.assertFalse(w.cli_busy)
            self.assertTrue(p.pi_button.isEnabled())
        finally:w.reader=None;w.close();self.app.processEvents()

    def test_playback_disables_pi_control_without_a_live_reader(self):
        w=Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='serial',baud=115200,port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3))
        try:
            p=w.adaptive;s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1));s.update(learn_flags=768,algo=2,controller_ms=10)
            w.consume_sample(s);p.set_command_enabled(True)
            self.assertTrue(p.pi_button.isEnabled())
            w.lab.decoded=[{'receipt_s':0.0}];w.lab.toggle_play()
            self.assertTrue(w.lab.playing);self.assertFalse(p.pi_button.isEnabled())
            w.lab.playing=False
        finally:w.reader=None;w.close();self.app.processEvents()

if __name__=='__main__':unittest.main()

