"""Exercise actual Setup controls with fake programmers; never access real hardware."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from PySide6 import QtCore,QtWidgets
import setup_backend as b
from scv2_dashboard import Dashboard,T2_FIELDS,demo_sample


def main():
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    out=ROOT/'.build/setup-review';out.mkdir(parents=True,exist_ok=True)
    fake=out/'fake-local';fake.mkdir(exist_ok=True)
    calls=[]
    def run(args,**kwargs):
        args=list(map(str,args));calls.append(args)
        if '-u' in args:
            i=args.index('-u');address=int(args[i+1],0);size=int(args[i+2]);p=Path(args[i+3]);p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(struct.pack('<III',1,2,3) if address==0x1FFF7590 else b'\xff'*size)
        if '-l' in args:return 'ST-LINK SN : REVIEWPROBE'
        return 'ST-LINK SN : REVIEWPROBE\nDevice ID : 0x468\nFlash size : 128 KBytes\nnSWBOOT0 : 0x0\nnBOOT0 : 0x1\nnBOOT1 : 0x1\n'
    with ExitStack() as stack:
        stack.enter_context(patch.object(b,'data_root',return_value=fake))
        w=Dashboard(argparse.Namespace(demo=False,transport='serial',baud=115200,udp_port=14551,port=None,exit_after=None,tcp_host='192.168.4.1',tcp_port=8881,packet_timeout=3))
        w.resize(1280,900);w.show();page=w.setup;w.poll_timer.stop();w.graph_timer.stop()
        stack.enter_context(patch.object(b,'Runner',return_value=run))
        stack.enter_context(patch.object(b,'tool_command',return_value=['FAKE-CUBE']))
        stack.enter_context(patch.object(QtWidgets.QMessageBox,'question',return_value=QtWidgets.QMessageBox.StandardButton.Yes))
        stack.enter_context(patch.object(QtWidgets.QMessageBox,'warning',return_value=QtWidgets.QMessageBox.StandardButton.Ok))
        def wait_job():
            deadline=time.monotonic()+10
            while page.job is not None and time.monotonic()<deadline:app.processEvents();time.sleep(.01)
            assert page.job is None,page.status.text()
        try:
            # Real verified public image copied from the firmware repo; production verifier stays enabled.
            image=ROOT.parent/'scv2/releases/bringup-2026-12-09/SCV2_Firmware.bin'
            page.images={'stm32':str(image)}
            page.stages.setCurrentRow(1);app.processEvents()
            page.inspect_button.click();assert not calls  # no bus-off confirmation
            page.bus_off.setChecked(True);page.inspect_button.click();wait_job()
            assert page.inspected and page.inspected['identity']['uid']=='000000010000000200000003'
            assert (Path(page.inspected['folder'])/'persistent-before.bin').stat().st_size==12288
            page.bus_off.setChecked(True);page.program_button.click();wait_job()
            assert page.last_transaction['programmed']
            assert not page.last_transaction['boot_verified']
            s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1))
            s.update(controller_ms=1000,decision=4,feedback=3,can_link=1,can_e_fresh=0,held_budget_mW=70000,
                     vb_mV=24000,vc_mV=25000,vcap_max_mV=26300,uvlo=0,swen_out=0,
                     algo=2,gain_p_ppm=1000000,gain_n_ppm=967141,offset_p_uA=-609163,offset_n_uA=-1009824,
                     windows_p=309,windows_n=144,learn_accept=440,checkpoint_gen=10,learn_flags=4)
            w.consume_sample(s)
            d1='D1,1000,2DF9BBF6,000000010000000200000003,40000000,440,32,309,144,2000000,253983,-3000000,2177039,600000,2,0,750,-125,1250000,600,50000,500000'
            w.consume_packet((d1+'\n').encode(),None)
            page.refresh();app.processEvents()
            assert w.hud_page.monitor.budget=='65 W'
            for i in range(5):
                page.stages.setCurrentRow(i);app.processEvents();w.grab().save(str(out/f'{i+1:02d}-setup.png'))
                assert w.width()==1280
            page.sample_at=time.monotonic()-5;page.stages.setCurrentRow(3);page.refresh();app.processEvents()
            w.tabs.setCurrentWidget(w.hud_page);w.hud_page.refresh_quality(w.hud_page.received_at+5);app.processEvents()
            assert w.hud_page.monitor.dials['bus'].value is None;w.grab().save(str(out/'06-stale.png'))
            with patch.object(QtWidgets.QFileDialog,'getExistingDirectory',return_value=str(out)):
                page.export_report();wait_job()
            assert page.status.text().startswith('Saved'),page.status.text()
            (out/'verification.json').write_text(json.dumps({'passed':True,'hardware_access':False,'actual_setup_controls':True,
                'calls':calls,'report_status':page.status.text(),'width':w.width()},indent=2),encoding='utf-8')
            print('Setup controls: guarded inspect, backup, verified programming, boot pending, board/dropout/stale, report: PASS')
        finally:w.close();app.processEvents()


if __name__=='__main__':main()
