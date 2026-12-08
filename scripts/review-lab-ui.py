"""Exercise real Lab controls, render states, export matching plots, compare CLI data.

Hardware-free and offscreen. --full runs the same 210 s online/frozen experiment
used by the SCV2 validation script; the default is a one-second process smoke.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
from scv2_dashboard import Dashboard


def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--full',action='store_true'); parser.add_argument('--from-export',type=Path); args=parser.parse_args()
    out=ROOT/'.build/lab-ui-review'; out.mkdir(parents=True,exist_ok=True)
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window=Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='udp',baud=115200,port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3))
    window.resize(1360,900); window.tabs.setCurrentWidget(window.lab); window.show(); app.processEvents()
    lab=window.lab; errors=[]; lab.warn=errors.append
    try:
        assert window.width()==1360,window.width()
        window.grab().save(str(out/'01-setup.png'))
        lab.case_selector.setCurrentIndex(lab.case_selector.findData('retention'))
        assert lab.inputs['Duration (s)'].value()==210
        if not args.full and args.from_export is None: lab.inputs['Duration (s)'].setValue(1)
        lab.mode.setCurrentIndex(lab.mode.findData('adaptive_weighted')); lab.compare.setChecked(True)
        if args.from_export is None:
            QtTest.QTest.mouseClick(lab.run_button,QtCore.Qt.LeftButton); app.processEvents()
            assert lab.worker is not None,errors
            assert not lab.case_selector.isEnabled()
            assert len(lab.rows)==0
            window.grab().save(str(out/'02-running.png'))
            deadline=time.monotonic()+1200
            while lab.worker is not None and time.monotonic()<deadline:
                app.processEvents(); time.sleep(.02)
            assert lab.worker is None,errors
            assert lab.sim_results is not None,errors
            assert not errors,errors
        else:
            def load(path):
                with path.open() as file: return [{k:float(v) for k,v in row.items()} for row in csv.DictReader(file)]
            saved=args.from_export
            rows=load(saved/'simulation.csv'); summary=json.loads((saved/'simulation_summary.json').read_text())
            summary['comparison_rows']=load(saved/'frozen_comparison.csv')
            lab.last_sim_config=json.loads((saved/'simulation_config.json').read_text())
            lab.last_run_label=lab.case_selector.currentText(); lab.last_algorithm_label=lab.mode.currentText()
            lab.sim_result((rows,[],summary)); lab.sim_finished(); app.processEvents()
        assert lab.sim_progress.value()==100
        online=lab.sim_results[0]; frozen=lab.sim_results[2]['comparison_rows']
        assert len(online)==len(frozen)
        checks={'actual_controls_used':args.from_export is None,'render_saved_result':args.from_export is not None,'batch_only_results':True,'online_frozen_rows':len(online),'viewport_width':window.width()}
        if args.full:
            for name,actual in [('weighted_seed7_online',online),('weighted_seed7_frozen',frozen)]:
                golden=ROOT.parent/'scv2/simulation/results/holdover_final'/('retention' if name.endswith('_online') else name)/'trajectory.csv'
                assert golden.exists(),golden
                with golden.open() as file: expected=list(csv.DictReader(file))
                assert len(expected)==len(actual),(len(expected),len(actual))
                for key in ('time_s','load_W','buffer_J','gain_pos','gain_neg','offset_pos_A','offset_neg_A','windows_pos','windows_neg','dac','swen'):
                    np.testing.assert_allclose([float(r[key]) for r in expected],[r[key] for r in actual],rtol=0,atol=1e-9,err_msg=name+': '+key)
                checks[name+'_matches_cli']=True
        summary=lab.sim_results[2]
        if args.from_export is None:
            assert 'buffer_never_zero' in summary
            assert lab.buffer_check.text().startswith('PASS:' if summary['buffer_never_zero'] else 'FAIL:')
            minimum=min(summary['minimum_buffer_J'],summary['minimum_referee_buffer_J'])
            assert lab.metrics['minimum'].text()==f"{minimum:.3f} J"
            checks['full_rate_buffer_check_visible']=True
        if args.full:
            audit_path=ROOT.parent/'scv2/simulation/results/holdover_final/retention/summary.json'
            if audit_path.exists():
                audit=json.loads(audit_path.read_text())
                for key in ('minimum_buffer_J','minimum_referee_buffer_J','buffer_empty_s','first_buffer_zero_s','buffer_never_zero'):
                    assert summary[key]==audit[key],(key,summary[key],audit[key])
                checks['buffer_metrics_match_cli_audit']=True
        for index,name in enumerate(('control','calibration','learning','retention')):
            lab.result_tabs.setCurrentIndex(index); app.processEvents(); QtTest.QTest.qWait(80); window.grab().save(str(out/('03-'+name+'.png')))
        window.resize(1280,800); app.processEvents(); assert window.width()==1280
        window.grab().save(str(out/'04-1280x800.png'))
        with patch('lab_page.QtWidgets.QFileDialog.getExistingDirectory',return_value=str(out)):
            lab.export()
        assert not errors,errors
        exported=max(out.glob('analysis-*'),key=lambda p:p.stat().st_mtime)
        assert (exported/'report.html').exists()
        assert (exported/'calibration.png').stat().st_size>1000
        assert (exported/'frozen_comparison.csv').exists()
        checks['matching_report_export']=True; checks['export']=str(exported)
        (out/('render_verification.json' if args.from_export else 'verification.json')).write_text(json.dumps(checks,indent=2))
        print(json.dumps(checks,indent=2),flush=True)
    finally:
        window.close(); app.processEvents()


if __name__=='__main__': main()
