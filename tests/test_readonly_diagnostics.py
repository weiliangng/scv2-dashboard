"""D1 parity over USB/Wi-Fi, strict parsing, stale indication and rate isolation."""
import argparse
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard, FIELDS, demo_sample
from readonly_diagnostics import parse_d1, evidence_text

D1 = ('D1,1000,12345678,003A000E35354B1332303432,40000000,617,4,600,400,'
      '2000000,153000,-3000000,2199000,600000,2,0,750,-125,1250000,600,50000,500000')


class ReadonlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_strict_units_identity_and_gate_description(self):
        d = parse_d1(D1)
        self.assertEqual(d['spread_p_uA'], 153000)
        self.assertIn('Charge: spread 0.153 A / 0.600 A; gain needs', evidence_text(d))
        self.assertIn('Discharge: spread 2.199 A / 0.600 A; gain eligible', evidence_text(d))
        self.assertIsNone(parse_d1('T2,0'))
        for bad in (D1+',0', D1.replace('003A000E', 'bad'),
                    D1.replace(',153000,', ',1.5,'), D1.replace(',2,0,750,', ',4,0,750,'),
                    D1.replace('1000,12345678', '-1,12345678')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_d1(bad)

    def test_usb_and_fragmented_wireless_match_and_dont_inflate_sample_rate(self):
        args = argparse.Namespace(demo=False, transport='tcp', baud=115200,
                                  udp_port=14551, port=None, exit_after=None, packet_timeout=3)
        windows = [Dashboard(args), Dashboard(args)]
        try:
            for w in windows:
                w.poll_timer.stop();w.graph_timer.stop()
            direct, wifi = windows
            direct.consume_packet((D1+'\r\n').encode(), None, received_at=10)
            payload = ('W1,17,1000000,1100000,0,'+D1+'\n').encode()
            wifi.consume_packet(payload[:25], None, wireless=True, received_at=10)
            self.assertIsNone(wifi.adaptive.diagnostics)
            wifi.consume_packet(payload[25:], None, wireless=True, received_at=10)
            self.assertEqual(direct.adaptive.diagnostics, wifi.adaptive.diagnostics)
            self.assertEqual(len(wifi.graph_history), 0)
            self.assertEqual(wifi.wireless_timeline.sample_hz, 0)
            for seq in range(2):
                sample = demo_sample(seq)
                line = 'T1,'+','.join(str(sample[f.name]) for f in FIELDS)
                wifi.consume_packet(f'W1,17,{1010000+seq*10000},1110000,0,{line}\n'.encode(),
                                    None, wireless=True)
            self.assertEqual(wifi.wireless_timeline.sample_hz, 100)
            self.assertEqual(len(wifi.graph_history), 2)
            self.assertEqual(wifi.frame_gaps, 0)
            wifi.consume_packet(f'W1,17,3020000,3120000,0,{D1}\n'.encode(), None, wireless=True)
            self.assertEqual(wifi.wireless_timeline.sample_hz, 0)
            with patch('adaptive_page.time.monotonic', return_value=14):
                direct.adaptive._render_evidence()
            self.assertIn('STALE', direct.adaptive.evidence.text())
            self.assertFalse(wifi.adaptive.calibration_menu.isEnabled())
        finally:
            for w in windows:w.close()

    def test_restored_counts_do_not_imply_new_accepted_attempt(self):
        d = parse_d1(D1)
        d['weight_ppm'] = 0
        self.assertIn('no accepted attempt reported since learner initialization', evidence_text(d))


if __name__ == '__main__':
    unittest.main()
