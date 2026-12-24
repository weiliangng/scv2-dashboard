"""The live dashboard must work without any sibling firmware or simulator."""
import argparse
import importlib.abc
import os
from pathlib import Path
import subprocess
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))


class StandaloneTests(unittest.TestCase):
    def test_ui_imports_and_recording_without_simulator(self):
        script = '''
import importlib.abc, sys
class BlockSimulator(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'scv2_sim' or fullname.startswith('scv2_sim.'):
            raise ImportError('Simulator dependency forbidden')
sys.meta_path.insert(0, BlockSimulator())
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard
import argparse
app=QtWidgets.QApplication([])
w=Dashboard(argparse.Namespace(demo=False, exit_after=None, transport='serial',
    baud=115200, port=None, udp_port=14551, tcp_host='127.0.0.1', tcp_port=8881, packet_timeout=3))
try:
    assert [w.tabs.tabText(i) for i in range(w.tabs.count())] == ['HUD','Setup','Readouts','Graphs','USB CLI','LT8708 debug']
    assert not hasattr(w, 'lab')
    assert w.new_recording.text() and w.export_recording.text()
    assert not any(n == 'scv2_sim' or n.startswith('scv2_sim.') for n in sys.modules)
finally:
    w.close()
'''
        env = os.environ | {'PYTHONPATH': str(ROOT/'src'), 'QT_QPA_PLATFORM': 'offscreen'}
        result = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
