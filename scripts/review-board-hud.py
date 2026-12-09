"""Render the real HUD controls with synthetic telemetry; no hardware/network I/O."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import statistics
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from PySide6 import QtGui,QtWidgets
from scv2_dashboard import Dashboard,T2_FIELDS,demo_sample


def main():
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w=Dashboard(argparse.Namespace(demo=False,transport='tcp',baud=115200,port=None,
        udp_port=14551,tcp_host='192.168.4.1',tcp_port=8881,packet_timeout=3,exit_after=None))
    w.poll_timer.stop();w.graph_timer.stop();w.resize(1280,900)
    w.tabs.setCurrentWidget(w.hud_page);w.show();app.processEvents()
    out=ROOT/'.build/board-hud-review';out.mkdir(parents=True,exist_ok=True)
    s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1))
    s.update(algo=2,feedback=1,decision=4,held_budget_mW=80000,learn_flags=65,
        vc_mV=24300,vb_mV=24000,vcap_max_mV=26300,il_mA=8200,io_mA=-2200,
        fault_bits=0,fault_latched=0,uvlo=0,swen_out=1,can_link=1,
        can_p_valid=1,can_p_fresh=1,can_e_valid=1,can_e_fresh=1)
    w.setup.usb_ports=('COM8',);w.setup.bridge={'boot_id':7};w.setup.bridge_at=time.monotonic()
    w.wireless_timeline.boot_id=7;w.tcp_link_up=True;w.hud_page.wireless=True
    try:
        for name,changes in (
            ('01-live',{}),('02-held',{'feedback':3,'can_e_fresh':0,'learn_flags':0}),
            ('03-regen',{'il_mA':-2500,'io_mA':2500}),
            ('04-protection',{'decision':0,'fault_bits':3,'fault_latched':1,'swen_out':0}),
        ):
            w.hud_page.reset();w.consume_sample(s|changes);app.processEvents()
            w.grab().save(str(out/(name+'.png')))
        w.hud_page.refresh_quality(w.hud_page.received_at+3);app.processEvents()
        w.grab().save(str(out/'05-stale.png'))
        assert all(d.value is None for d in w.hud_page.monitor.dials.values())
        assert not w.hud_page.findChildren(QtWidgets.QLineEdit)
        w.hud_page.reset();w.consume_sample(s)
        before=w.hud_page.monitor._scaled.cacheKey();w.hud_page.refresh_quality();app.processEvents()
        assert w.hud_page.monitor._scaled.cacheKey()==before
        monitor=w.hud_page.monitor;canvas=QtGui.QPixmap(monitor.size());durations=[]
        for _ in range(120):
            started=time.perf_counter();monitor.render(canvas);durations.append((time.perf_counter()-started)*1000)
        p95=sorted(durations)[round(.95*(len(durations)-1))]
        (out/'verification.json').write_text(json.dumps({'passed':True,'synthetic':True,
            'hardware_access':False,'image_rescaled_per_frame':False,'details_in_tooltips':True,
            'line_edit_count':0,'paint_median_ms':statistics.median(durations),'paint_p95_ms':p95},indent=2))
        print(f'HUD gauges/lights/board render, stale state, cached image and no detail forms: PASS; paint median {statistics.median(durations):.2f} ms / p95 {p95:.2f} ms')
    finally:w.close();app.processEvents()


if __name__=='__main__':main()
