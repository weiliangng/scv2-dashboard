import argparse
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from scv2_dashboard import FIELDS,T2_FIELDS,Dashboard,demo_sample,parse_t1
from wireless import WirelessRecord


def sample():
    s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1))
    s.update(algo=2,feedback=3,held_budget_mW=70000,pi_trim_mW=-5000,
        gain_p_ppm=1060000,offset_p_uA=450000,gain_n_ppm=940000,offset_n_uA=-350000,
        a_p_mcount=2800000,b_p_mcount=-117000,a_n_mcount=2800000,b_n_mcount=132000,
        checkpoint_gen=3,map_ver=9,learn_flags=4,can_link=1,cmd_age_ms=900,controller_ms=2000)
    return s


class AdaptiveTelemetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_versioned_parser_and_wireless_preserve_t1(self):
        old=demo_sample(1)
        self.assertEqual(parse_t1('T1,'+','.join(str(old[f.name]) for f in FIELDS)),old)
        s=sample();wire='T2,'+','.join(str(s[f.name]) for f in T2_FIELDS)
        self.assertEqual(parse_t1(wire),s)
        self.assertEqual(parse_t1(WirelessRecord.parse('W1,1,100,200,0,'+wire).telemetry),s)
        with self.assertRaises(ValueError):parse_t1('T2,'+','.join('0' for _ in FIELDS))

    def test_holdover_graph_hud_and_export(self):
        from scv2_dashboard import graph_values
        from hud import hud_values
        from session_capture import measurement_row
        s=sample();s.update(decision=4,mode_req=0,can_p_fresh=0)
        self.assertEqual(graph_values(s)[3],70)
        self.assertEqual(hud_values(s).budget_w,70)
        self.assertEqual(measurement_row(1,s)['reported_gain_p_ppm'],1060000)
        self.assertNotIn('reported_gain_p_ppm',measurement_row(1,demo_sample(1)))

    def test_board_page_displays_reported_map_and_persistence(self):
        args=argparse.Namespace(demo=False,exit_after=None,transport='udp',baud=115200,port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3)
        window=Dashboard(args)
        try:
            window.consume_sample(sample());page=window.adaptive
            self.assertEqual(page.values['budget'].text(),'70.0 W')
            self.assertIn('1.060000',page.values['charge'].text())
            self.assertIn('0.450000',page.values['charge'].text())
            self.assertIn('generation 3',page.values['checkpoint'].text())
            self.assertIn('boot restored',page.values['checkpoint'].text())
            self.assertIn('Learning held',page.summary.text())
            self.assertFalse(page.save.isEnabled())
            window.consume_sample(demo_sample(2))
            self.assertFalse(page.reported)
            self.assertIn('not reported',page.summary.text())
        finally:window.close();self.app.processEvents()


if __name__=='__main__':unittest.main()
