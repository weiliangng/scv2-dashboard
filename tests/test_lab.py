"""End-to-end capture/replay/shadow tests; all transports are fake or loopback."""
import argparse
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import queue
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard, FIELDS, NewlineStreamParser, SerialReader, demo_sample, parse_t1
from lab_core import SessionRecorder, decode_session, read_session, measurement_row
from scv2_sim.model import Config
from scv2_sim.run import simulate, write_t1
from lab_page import SimulationWorker
from wireless import WirelessRecord, WirelessTimeline


def wire(sample): return ('T1,'+','.join(str(sample[f.name]) for f in FIELDS)+'\n').encode()


def decode(path): return decode_session(path,parse_t1,NewlineStreamParser,WirelessRecord,WirelessTimeline)


class SessionTests(unittest.TestCase):
    def test_raw_fragment_capture_roundtrip_before_display_discards(self):
        from test_serial import FakeSerial
        a,b=wire(demo_sample(1)),wire(demo_sample(2))
        with tempfile.TemporaryDirectory() as temp:
            recorder=SessionRecorder(); recorder.start(Path(temp)/'run',{'label':'test'})
            fake=FakeSerial([a[:19],a[19:]+b])
            reader=SerialReader('fake',115200,False,queue.Queue(maxsize=1)); reader.capture=recorder
            with patch('scv2_dashboard.serial.Serial',return_value=fake):
                reader.start()
                try:
                    self.assertTrue(fake.drained.wait(2))
                    time.sleep(.3)
                    lines,dropped=reader.inbox.drain(time.monotonic())
                    self.assertGreater(dropped,0); self.assertEqual(lines,[])
                finally: reader.stop(); reader.join(2)
            recorder.stop()
            metadata,records,errors=decode(Path(temp)/'run')
            self.assertTrue(metadata['complete']); self.assertEqual(metadata['dropped_chunks'],0)
            self.assertEqual([r['sample']['seq'] for r in records],[1,2]); self.assertEqual(errors,0)

    def test_recorder_overflow_is_counted_and_writer_error_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            r=SessionRecorder(); r.start(Path(temp)/'run',{})
            with patch.object(r.queue,'put_nowait',side_effect=queue.Full): r.record('udp',b'lost')
            r.stop()
            metadata,_=read_session(Path(temp)/'run')
            self.assertEqual(metadata['dropped_chunks'],1)
        class BadFile:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def write(self,*args): raise OSError('disk full')
        r=SessionRecorder(); r.queue=queue.Queue(); r.queue.put({'test':1})
        r._write(BadFile()); self.assertEqual(r.error,'disk full')

    def test_simulator_is_one_shared_dependency(self):
        import scv2_sim
        root=Path(__file__).resolve().parents[1]
        owner=root.parent/'scv2/simulation/scv2_sim'
        self.assertFalse((root/'src/sim_engine').exists())
        self.assertFalse((root/'src/scv2_sim').exists())
        self.assertEqual(Path(scv2_sim.__file__).resolve().parent,owner.resolve())

    def test_wireless_capture_clock_survives_batched_receipts_and_reboot(self):
        with tempfile.TemporaryDirectory() as temp:
            r=SessionRecorder(); r.start(Path(temp)/'run',{})
            payload=b''.join(f'W1,7,{t},{200000},0,'.encode()+wire(demo_sample(i)) for i,t in enumerate((100000,110000,120000)))
            r.record('tcp',payload)
            r.record('tcp',b'W1,8,10,20,0,'+wire(demo_sample(0)))
            r.stop(); _,rows,errors=decode(Path(temp)/'run')
            self.assertEqual(errors,0)
            self.assertEqual([x['time_s'] for x in rows[:3]],[0,.01,.02])
            self.assertNotEqual(rows[2]['epoch'],rows[3]['epoch'])

    def test_reconnect_discards_partial_record_and_corrupt_capture_fails_loudly(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'run'; r=SessionRecorder(); r.start(p,{})
            r.record('serial',wire(demo_sample(1))[:10]); r.record('serial',event='disconnect')
            r.record('serial',wire(demo_sample(2))); r.stop()
            _,rows,_=decode(p); self.assertEqual(len(rows),1); self.assertEqual(rows[0]['sample']['seq'],2)
            with (p/'ingress.jsonl').open('a') as file: file.write('{bad\n')
            with self.assertRaises(ValueError): read_session(p)

    def test_recorder_finishes_and_reports_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            r=SessionRecorder(); r.start(Path(temp)/'run',{})
            r.record('serial',b'test'); r.stop()
            self.assertEqual(r.written,1)
            self.assertFalse(r.thread.is_alive())


class BoundaryTests(unittest.TestCase):
    def test_telemetry_projection_never_invents_learning_or_policy_outputs(self):
        for k in range(200):
            row=measurement_row(k*.01,demo_sample(k))
            self.assertNotIn('offset_pos_A',row)
            self.assertNotIn('shadow_pset_W',row)
            self.assertEqual(row['observed_dac'],demo_sample(k)['dac1_ch1'])

    def test_external_unavailability_disables_simulated_power(self):
        rows,_,_=simulate(Config(duration=.15,dropout_start=100),'adaptive',inputs=lambda t:(24,25,80,False,False,False))
        self.assertTrue(all(not row['swen'] for row in rows))
        self.assertTrue(all(not row['fresh'] for row in rows))

    def test_simulator_owns_exported_controller_state(self):
        rows,_,summary=simulate(Config(duration=2,activation_policy='scv2'),'adaptive')
        state=summary['controller_state']
        self.assertEqual(state['origin'],'stm32-controller-model')
        self.assertEqual(state['offsets_A'],[rows[-1]['offset_pos_A'],rows[-1]['offset_neg_A']])
        self.assertGreater(state['accepted_windows'][0],0)

    def test_ui_does_not_import_learning_or_control_algorithms(self):
        import ast
        root=Path(__file__).resolve().parents[1]/'src'
        for name in ('lab_page.py','lab_core.py','simulator_client.py'):
            tree=ast.parse((root/name).read_text(encoding='utf-8-sig'))
            imports=[n for n in ast.walk(tree) if isinstance(n,ast.ImportFrom)]
            self.assertTrue(all(n.module not in ('scv2_sim.model','scv2_sim.run') for n in imports),name)



class LabUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        args=argparse.Namespace(demo=False,exit_after=None,transport='udp',baud=115200,port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3)
        self.window=Dashboard(args)
        self.lab_errors=[]
        self.window.lab.warn=self.lab_errors.append
        self.window.lab.case_selector.setCurrentIndex(self.window.lab.case_selector.findData('manual'))

    def tearDown(self): self.window.close(); self.app.processEvents()

    def test_ui_algorithms_share_one_scv2_supervisor(self):
        lab=self.window.lab
        for index in range(lab.mode.count()):
            lab.mode.setCurrentIndex(index)
            self.assertEqual(lab.settings()['activation_policy'],'scv2')
        self.assertFalse(hasattr(lab,'policy'))

    def test_full_rate_depletion_is_visible_even_between_graph_samples(self):
        lab=self.window.lab
        c=Config(duration=.03,dt=.0001,initial_buffer=.1)
        result=simulate(c,'adaptive',inputs=lambda t:(24,1000 if .002<=t<.003 else -100,80,False,False,False))
        self.assertTrue(all(r['buffer_J']>0 for r in result[0]))
        lab.sim_result(result)
        self.assertEqual(lab.metrics['minimum'].text(),'0.000 J')
        self.assertTrue(lab.buffer_check.text().startswith('FAIL:'))

    def test_lab_controls_simulation_export_and_session_replay(self):
        lab=self.window.lab
        lab.inputs['Duration (s)'].setValue(1)
        lab.start_simulation()
        deadline=time.monotonic()+20
        while lab.worker is not None and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.01)
        process=lab.worker.process if lab.worker else None
        self.assertIsNone(lab.worker,self.lab_errors); self.assertIsNotNone(lab.sim_results,self.lab_errors)
        self.assertEqual(lab.controller_state['origin'],'stm32-controller-model')
        self.assertGreater(len(lab.rows),50)
        with tempfile.TemporaryDirectory() as temp, patch('lab_page.QtWidgets.QFileDialog.getExistingDirectory',return_value=temp):
            lab.export()
            out=next(Path(temp).glob('analysis-*'))
            self.assertTrue((out/'simulation.csv').exists()); self.assertTrue((out/'controller_state.json').exists())
            self.assertTrue((out/'report.html').exists()); self.assertTrue((out/'calibration.png').exists())
            # Feed a real-format recorded session through the same Open / Play workflow.
            r=SessionRecorder(); session=Path(temp)/'recorded'; r.start(session,{})
            r.record('udp',wire(demo_sample(1))+wire(demo_sample(2))); r.stop()
            with patch('lab_page.QtWidgets.QFileDialog.getExistingDirectory',return_value=str(session)):
                lab.open_session()
            self.assertEqual(len(lab.decoded),2)
            lab.toggle_play(); lab.play_tick(); self.app.processEvents()
            self.assertEqual(self.window.last_sample['seq'],2)
            self.assertTrue(lab.rows)
            self.assertIsNone(lab.controller_state)
            self.assertNotIn('offset_pos_A',lab.rows[-1])
            self.assertFalse(hasattr(lab,'observer'))
            with patch('lab_page.QtWidgets.QFileDialog.getExistingDirectory',return_value=temp): lab.export()
            outputs=sorted(Path(temp).glob('analysis-*'))
            passive=outputs[-1]
            self.assertTrue((passive/'telemetry.csv').exists())
            self.assertFalse((passive/'controller_state.json').exists())
            self.assertFalse((passive/'review-commands.txt').exists())

    def test_noisy_preset_runs_inside_simulator_instead_of_manual_input(self):
        lab=self.window.lab
        lab.load_noisy_preset(); lab.inputs['Duration (s)'].setValue(1)
        lab.inputs['Load (W)'].setValue(777)
        self.assertEqual(lab.settings()['dt'],.0001)
        self.assertEqual(lab.settings()['measurement_noise_peak_W'],50)
        lab.start_simulation(); deadline=time.monotonic()+20
        while lab.worker is not None and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.01)
        self.assertIsNotNone(lab.sim_results,self.lab_errors)
        self.assertTrue(all(19<r['load_W']<31 for r in lab.sim_results[0]))
        self.assertTrue(any(abs(r['measurement_noise_W'])>.1 for r in lab.sim_results[0]))
        # Returning to real telemetry clears simulator-only learning state/curves.
        lab.live_sample(demo_sample(9),time.monotonic(),'live')
        self.assertIsNone(lab.controller_state)
        self.assertNotIn('offset_pos_A',lab.rows[-1])

    def test_simulation_plots_only_after_completion_and_freezes_inputs(self):
        lab=self.window.lab; lab.inputs['Duration (s)'].setValue(3)
        lab.start_simulation(); progress=[]
        lab.worker.progress.connect(lambda percent:progress.append((percent,len(lab.rows))))
        self.assertFalse(lab.inputs['Load (W)'].isEnabled())
        # Even a programmatic change cannot alter an already-submitted batch.
        lab.inputs['Load (W)'].setValue(999)
        deadline=time.monotonic()+20
        while lab.worker is not None and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.01)
        self.assertIsNotNone(lab.sim_results,self.lab_errors)
        self.assertTrue(progress)
        self.assertTrue(all(count==0 for _,count in progress))
        self.assertEqual(lab.sim_progress.value(),100)
        self.assertTrue(lab.inputs['Load (W)'].isEnabled())
        self.assertTrue(all(row['load_W']==25 for row in lab.sim_results[0]))
        self.assertEqual(len(lab.rows),300)
        self.assertEqual(len(lab.curves['energy_J'].getData()[0]),300)

    def test_completed_simulation_preserves_more_than_live_history_limit(self):
        lab=self.window.lab
        _,events,summary=simulate(Config(duration=.02),'adaptive')
        row=simulate(Config(duration=.02),'adaptive')[0][0]
        rows=[{**row,'time_s':k*.01} for k in range(35001)]
        lab.sim_result((rows,events,summary)); lab.sim_finished()
        self.assertEqual(len(lab.rows),35001)
        self.assertEqual(lab.rows[0]['time_s'],0)
        self.assertEqual(lab.rows[-1]['time_s'],350)
        self.assertEqual(len(lab.curves['energy_J'].getData()[0]),35001)

    def test_load_scenario_selection_preserves_batch_workflow(self):
        lab=self.window.lab
        self.assertEqual(lab.case_selector.count(),30)
        index=lab.case_selector.findData('broadband'); self.assertGreaterEqual(index,0)
        lab.mode.setCurrentIndex(lab.mode.findData('adaptive_strict'))
        lab.case_selector.setCurrentIndex(index)
        cfg=lab.settings()
        self.assertEqual(cfg['load_noise_kind'],'bandlimited')
        self.assertEqual(cfg['measurement_noise_peak_W'],50)
        self.assertEqual(cfg['load_pattern'],'random_steps')
        self.assertEqual(cfg['idle_seconds'],0)
        self.assertEqual(cfg['learning_observer'],'strict')
        lab.inputs['Duration (s)'].setValue(1)
        lab.start_simulation(); progress=[]
        lab.worker.progress.connect(lambda p:progress.append(len(lab.rows)))
        deadline=time.monotonic()+20
        while lab.worker is not None and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.01)
        self.assertIsNotNone(lab.sim_results,self.lab_errors)
        self.assertTrue(all(n==0 for n in progress))
        self.assertTrue(lab.case_selector.isEnabled())

    def test_unified_selection_no_apply_buttons_and_retention_comparison(self):
        from PySide6 import QtTest, QtCore
        lab=self.window.lab
        buttons={b.text() for b in lab.findChildren(QtWidgets.QPushButton)}
        self.assertFalse(buttons&{'Load selected scenario','Noisy linear preset','Applied DAC learner','Start simulation'})
        self.assertEqual(lab.mode.count(),4)
        lab.case_selector.setCurrentIndex(lab.case_selector.findData('retention'))
        self.assertEqual(lab.inputs['Duration (s)'].value(),210)
        lab.mode.setCurrentIndex(lab.mode.findData('adaptive_weighted'))
        lab.inputs['Duration (s)'].setValue(1)
        QtTest.QTest.mouseClick(lab.run_button,QtCore.Qt.LeftButton)
        deadline=time.monotonic()+30
        while lab.worker is not None and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.01)
        self.assertIsNotNone(lab.sim_results,self.lab_errors)
        m=lab.sim_results[2]
        self.assertEqual(m['experiment'],'retention'); self.assertTrue(m['comparison_rows'])
        self.assertTrue(m['stages']); self.assertEqual(m['run_configuration']['learning_observer'],'weighted')
        self.assertEqual(len(lab.truth_curves['gain_pos'].getData()[0]),2)
        self.assertEqual(len(lab.frozen_curves['gain_pos'].getData()[0]),len(m['comparison_rows']))
        self.assertEqual(lab.result_tabs.tabText(1),'Calibration')
        self.assertEqual(len(lab.legends['Charge gain'].items),3)

    def test_retention_plot_and_export_cross_calibration_boundary(self):
        import csv
        lab=self.window.lab
        row=simulate(Config(duration=.02),'adaptive')[0][0]
        summary=simulate(Config(duration=.02),'adaptive')[2]
        rows=[{**row,'time_s':k*.01,'gain_pos':1+k*.00001} for k in range(6101)]
        summary['stages']=[dict(label='calibration',start_s=0,end_s=60),dict(label='after',start_s=60,end_s=61)]
        lab.sim_result((rows,[],summary)); lab.sim_finished()
        self.assertTrue(lab.result_tabs.isTabEnabled(3))
        self.assertTrue(math.isnan(lab.curves['gain_shift_pp'].getData()[1][0]))
        self.assertGreater(lab.curves['gain_shift_pp'].getData()[1][-1],0)
        with tempfile.TemporaryDirectory() as temp,patch('lab_page.QtWidgets.QFileDialog.getExistingDirectory',return_value=temp):
            lab.export()
            self.assertFalse(self.lab_errors)
            out=next(Path(temp).glob('analysis-*'))
            with (out/'measurements.csv').open() as file: exported=list(csv.DictReader(file))
            self.assertEqual(len(exported),6101)
            self.assertTrue(math.isnan(float(exported[0]['gain_shift_pp'])))
            self.assertGreater(float(exported[-1]['gain_shift_pp']),0)
            self.assertTrue((out/'retention.png').exists())

    def test_weighted_observer_process_and_information_reload(self):
        lab=self.window.lab; lab.enable_weighted_observer()
        self.assertEqual(lab.settings()['learning_observer'],'weighted')
        lab.inputs['Duration (s)'].setValue(2); lab.start_simulation()
        deadline=time.monotonic()+20
        while lab.worker is not None and time.monotonic()<deadline:
            self.app.processEvents(); time.sleep(.01)
        self.assertIsNotNone(lab.sim_results,self.lab_errors)
        state=lab.controller_state
        self.assertEqual(state['learning_observer'],'weighted')
        self.assertIn('info',state['observer_state'])
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'state.json'; path.write_text(json.dumps(state))
            with patch('lab_page.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(path),'')):
                lab.load_controller_state()
        cfg=lab.settings()
        self.assertEqual(cfg['initial_observer_state'],state['observer_state'])
        self.assertEqual(cfg['initial_learned_offsets'],state['offsets_A'])
        lab.case_selector.setCurrentIndex(lab.case_selector.findData('random_steps_both'))
        self.assertEqual(lab.settings()['initial_observer_state'],state['observer_state'])
        self.assertEqual(lab.settings()['learning_observer'],'weighted')

    def test_close_stops_running_simulation(self):
        self.window.lab.start_simulation(); worker=self.window.lab.worker
        self.window.close(); self.app.processEvents()
        self.assertFalse(worker.isRunning())


if __name__=='__main__': unittest.main()
