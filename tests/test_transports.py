"""Only the two supported live transports may be selected or started."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from PySide6 import QtWidgets
import scv2_dashboard as dashboard


class TransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_only_serial_and_tcp_controls(self):
        w=dashboard.Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='serial',
            baud=115200,port=None,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3))
        try:
            self.assertEqual([w.transport_combo.itemData(i) for i in range(w.transport_combo.count())],['serial','tcp'])
            self.assertFalse(hasattr(dashboard,'UdpReader'))
            self.assertFalse(hasattr(w,'udp_port'))
            w.show();self.app.processEvents()
            self.assertTrue(w.port_combo.isVisible())
            self.assertFalse(w.tcp_host.isVisible())
            w.transport_combo.setCurrentIndex(1);self.app.processEvents()
            self.assertFalse(w.port_combo.isVisible())
            self.assertTrue(w.tcp_host.isVisible())
            self.assertFalse(w.command_button.isEnabled())
        finally:
            w.close();self.app.processEvents()

    def test_removed_cli_options_are_rejected(self):
        for args in (['--transport','udp'],['--udp-port','14551']):
            result=subprocess.run([sys.executable,str(ROOT/'src/scv2_dashboard.py'),*args,'--self-test'],
                                  capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,2,result.stdout+result.stderr)


if __name__=='__main__':unittest.main()
