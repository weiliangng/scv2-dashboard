"""Render a synthetic D1/T2 wireless session; no real connection or board writes."""
import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/'src'))
from PySide6 import QtCore, QtWidgets
from scv2_dashboard import Dashboard, T2_FIELDS, demo_sample

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
w = Dashboard(argparse.Namespace(demo=False, transport='tcp', baud=115200, udp_port=14551,
    port=None, exit_after=None, tcp_host='192.168.4.1', tcp_port=8881, packet_timeout=3))
w.poll_timer.stop();w.graph_timer.stop()
w.resize(1280,900);w.tabs.setCurrentWidget(w.setup);w.setup.stages.setCurrentRow(4)
s = {f.name:0 for f in T2_FIELDS};s.update(demo_sample(100))
s.update(controller_ms=1000, algo=2, feedback=1, gain_p_ppm=1000000, offset_p_uA=41843,
         gain_n_ppm=1067961, offset_n_uA=836997, windows_p=600, windows_n=400,
         learn_accept=617, learn_reject=4, checkpoint_gen=22, can_link=1, learn_flags=69)
d1 = ('D1,1000,12345678,003A000E35354B1332303432,40000000,617,4,600,400,'
      '2000000,153000,-3000000,2199000,600000,2,0,750,-125,1250000,600,50000,500000')
t2 = 'T2,'+','.join(str(s[f.name]) for f in T2_FIELDS)
raw = f'W1,17,1000000,1100000,0,{t2}\nW1,17,1001000,1100000,0,{d1}\n'.encode()
sample=w.consume_packet(raw,None,wireless=True)
w.consume_sample(sample,record_history=False,hud_already_accumulated=True)
w.show();app.processEvents()
out=root/'.build/readonly-review';out.mkdir(parents=True,exist_ok=True)
w.grab().save(str(out/'wireless-calibration-1280.png'))
assert 'spread 0.153 A / 0.600 A; gain needs' in w.adaptive.evidence.text()
assert not w.adaptive.calibration_menu.isEnabled()
(out/'ui-review.json').write_text(json.dumps({'synthetic':True,'hardware_access':False,
    'wireless_calibration_menu_enabled':w.adaptive.calibration_menu.isEnabled(),
    'evidence':w.adaptive.evidence.text()},indent=2))
w.close();w.deleteLater()
QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
app.processEvents()
print(out/'wireless-calibration-1280.png')
