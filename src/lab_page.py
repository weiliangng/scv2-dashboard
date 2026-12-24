"""Passive telemetry dashboard and UI for the isolated controller simulator."""
from collections import deque
from itertools import takewhile
from datetime import datetime
import csv
import json
from pathlib import Path
import time

import math
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets, QtGui

from lab_core import SessionRecorder, decode_session, iter_decoded_session, export_telemetry, measurement_row
from simulator_client import SimulationWorker, default_settings, noisy_linear_settings, load_case_catalog, load_case_settings
from wireless import WirelessRecord, WirelessTimeline


def save_csv(path,rows):
    if not rows: raise ValueError('No analysis samples to export')
    with Path(path).open('w',newline='',encoding='utf-8') as file:
        fields=list(dict.fromkeys(key for row in rows for key in row))
        writer=csv.DictWriter(file,fieldnames=fields); writer.writeheader(); writer.writerows(rows)


class TestLab(QtWidgets.QWidget):
    def __init__(self,dashboard):
        super().__init__(); self.dashboard=dashboard; self.recorder=SessionRecorder()
        self.rows=deque(maxlen=6000); self.decoded=[]; self.play_index=0
        self.worker=None; self.sim_results=None; self.trace=None; self.last_live_wall=None; self.controller_state=None
        self._live_inputs=(24.,25.,80.)
        self._build()
        self._telemetry_recent=deque(maxlen=5000)
        self.timer=QtCore.QTimer(self); self.timer.timeout.connect(self.tick); self.timer.start(500)
        self.play_timer=QtCore.QTimer(self); self.play_timer.timeout.connect(self.play_tick); self.play_timer.start(10)
        self.playing=False; self.dirty=False; self.origin=None; self.epoch=None

    def _build(self):
        self._loading=False; self._seed_state=None; self._seed_name='Firmware defaults'
        self._base_config=default_settings(); self._plot_specs={}; self.graphs={}; self.frozen_curves={}; self.truth_curves={}; self.stage_items=[]
        layout=QtWidgets.QVBoxLayout(self); layout.setContentsMargins(12,12,12,8); layout.setSpacing(10)
        hint=QtWidgets.QLabel('Controller simulation and robot recordings. Simulation uses shared controller code and a modeled plant; no board commands are sent.')
        hint.setWordWrap(True); layout.addWidget(hint)
        split=QtWidgets.QSplitter(QtCore.Qt.Horizontal); layout.addWidget(split,1)
        scroll=QtWidgets.QScrollArea(); scroll.setWidgetResizable(True); scroll.setMinimumWidth(305); scroll.setMaximumWidth(400)
        side=QtWidgets.QWidget(); left=QtWidgets.QVBoxLayout(side); left.setContentsMargins(8,4,12,4); left.setSpacing(12)
        self.workspaces=QtWidgets.QTabWidget(); left.addWidget(self.workspaces)
        sim=QtWidgets.QWidget(); form=QtWidgets.QVBoxLayout(sim); form.setContentsMargins(8,12,8,8); form.setSpacing(10)
        self.case_selector=QtWidgets.QComboBox(); self.case_selector.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon); self.case_selector.setMinimumContentsLength(18)
        self.case_selector.addItem('Calibration + retention - 210 s','retention')
        for case in load_case_catalog()['cases']: self.case_selector.addItem(case['label'],case['id'])
        self.case_selector.addItem('Custom steady load','manual'); self.case_selector.addItem('Recorded robot load trace','trace')
        form.addWidget(QtWidgets.QLabel('Experiment')); form.addWidget(self.case_selector)
        self.experiment_note=QtWidgets.QLabel(); self.experiment_note.setWordWrap(True); self.experiment_note.setStyleSheet('color:#555;'); form.addWidget(self.experiment_note)
        form.addWidget(QtWidgets.QLabel('Algorithm'))
        self.mode=QtWidgets.QComboBox()
        for title,key in [('Adaptive - applied-DAC weighted','adaptive_weighted'),('Adaptive - strict windows','adaptive_strict'),('PI - fixed calibration','pi'),('Existing firmware policy','legacy')]: self.mode.addItem(title,key)
        form.addWidget(self.mode)
        policy_note=QtWidgets.QLabel('Shared SCV2 supervisor: original low-power burst and protection rules. PI targets 30 J in continuous mode.'); policy_note.setWordWrap(True); policy_note.setStyleSheet('color:#555;'); form.addWidget(policy_note)
        self.learn_gain=QtWidgets.QCheckBox('Learn gains as well as offsets'); self.learn_gain.setChecked(True); form.addWidget(self.learn_gain)
        self.compare=QtWidgets.QCheckBox('Compare: freeze calibration at 60 s'); self.compare.setChecked(True)
        self.compare.setToolTip('Run the same continuous experiment twice. The comparison stops learning at 60 s and keeps PI active.'); form.addWidget(self.compare)
        self.inputs={}; basic=QtWidgets.QFormLayout(); basic.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        specs=[('Duration (s)',60,1,7200),('Initial buffer (J)',30,0,60),('Initial Vcap (V)',20,1,30),('Load (W)',25,-150,1000),('Budget (W)',80,0,500),('Vbus (V)',24,1,40),('Charge error (A)',.45,-1.5,1.5),('Discharge error (A)',-.35,-1.5,1.5)]
        for name,value,lo,hi in specs:
            spin=QtWidgets.QDoubleSpinBox(); spin.setRange(lo,hi); spin.setDecimals(2); spin.setValue(value); self.inputs[name]=spin
            spin.valueChanged.connect(self.update_live_inputs)
            if name in ('Duration (s)','Initial buffer (J)','Initial Vcap (V)'): basic.addRow(name,spin)
        self.seed=QtWidgets.QSpinBox(); self.seed.setRange(0,1000000); self.seed.setValue(7); basic.addRow('Noise seed',self.seed); form.addLayout(basic)
        self.advanced=QtWidgets.QToolButton(); self.advanced.setText('Advanced settings'); self.advanced.setCheckable(True); self.advanced.setArrowType(QtCore.Qt.RightArrow); self.advanced.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.advanced_body=QtWidgets.QWidget(); av=QtWidgets.QVBoxLayout(self.advanced_body); av.setContentsMargins(0,0,0,0)
        af=QtWidgets.QFormLayout()
        for name in ('Load (W)','Budget (W)','Vbus (V)','Charge error (A)','Discharge error (A)'): af.addRow(name,self.inputs[name])
        av.addLayout(af)
        self.seed_label=QtWidgets.QLabel('Calibration seed: firmware defaults'); self.seed_label.setWordWrap(True); av.addWidget(self.seed_label)
        seed_row=QtWidgets.QHBoxLayout()
        for title,slot in [('Import calibration...',self.load_controller_state),('Reset seed',self.clear_calibration_seed)]:
            button=QtWidgets.QPushButton(title); button.clicked.connect(slot); seed_row.addWidget(button)
        av.addLayout(seed_row)
        note=QtWidgets.QLabel('Additional model parameters (JSON). Fields controlled above are excluded.'); note.setWordWrap(True); av.addWidget(note)
        self.config=QtWidgets.QPlainTextEdit(); self.config.setMinimumHeight(150); av.addWidget(self.config)
        self.advanced.toggled.connect(self.advanced_body.setVisible); self.advanced.toggled.connect(lambda opened:self.advanced.setArrowType(QtCore.Qt.DownArrow if opened else QtCore.Qt.RightArrow)); self.advanced_body.setVisible(False); form.addWidget(self.advanced); form.addWidget(self.advanced_body)
        controls=QtWidgets.QHBoxLayout(); self.run_button=QtWidgets.QPushButton('Run experiment'); self.run_button.setObjectName('labRun'); self.run_button.setStyleSheet('background:#1f6f5f;color:white;padding:8px;font-weight:600;')
        self.run_button.clicked.connect(self.start_simulation); self.stop_button=QtWidgets.QPushButton('Cancel'); self.stop_button.setEnabled(False); self.stop_button.clicked.connect(self.stop_simulation)
        controls.addWidget(self.run_button,1); controls.addWidget(self.stop_button); form.addLayout(controls)
        self.workspaces.addTab(sim,'Simulation')
        sessions=QtWidgets.QWidget(); sl=QtWidgets.QVBoxLayout(sessions); info=QtWidgets.QLabel('Connecting a source starts full telemetry recording automatically in sessions/. Choose another folder below or stop recording explicitly. Playback is passive; live learned calibration is in Board calibration.'); info.setWordWrap(True); sl.addWidget(info)
        for title,slot in [('New recording in folder...',self.record),('Stop recording',self.stop_record),('Open recording...',self.open_session),('Play / pause',self.toggle_play),('Restart playback',self.reset_analysis)]:
            button=QtWidgets.QPushButton(title); button.clicked.connect(slot); sl.addWidget(button)
        self.speed=QtWidgets.QDoubleSpinBox(); self.speed.setRange(.1,20); self.speed.setValue(1); sl.addWidget(QtWidgets.QLabel('Playback speed')); sl.addWidget(self.speed); sl.addStretch(1)
        self.workspaces.addTab(sessions,'Robot sessions'); left.addStretch(1); scroll.setWidget(side); split.addWidget(scroll)
        results=QtWidgets.QWidget(); right=QtWidgets.QVBoxLayout(results); right.setContentsMargins(8,0,0,0); right.setSpacing(10)
        top=QtWidgets.QHBoxLayout(); self.result_title=QtWidgets.QLabel('Ready to run'); self.result_title.setStyleSheet('font-size:16px;font-weight:600;'); top.addWidget(self.result_title,1)
        self.export_button=QtWidgets.QPushButton('Export results...'); self.export_button.clicked.connect(self.export); top.addWidget(self.export_button); right.addLayout(top)
        self.result_context=QtWidgets.QLabel('Select an experiment and algorithm, then run. Results appear after calculation completes.'); self.result_context.setWordWrap(True); right.addWidget(self.result_context)
        mg=QtWidgets.QGridLayout(); self.metrics={}
        for i,(key,title) in enumerate([('buffer','Buffer RMS error'),('switching','Switching enabled'),('minimum','Minimum buffer'),('zero','Time at zero'),('blocked','Voltage blocked'),('map','Map RMS error')]):
            holder=QtWidgets.QWidget(); box=QtWidgets.QVBoxLayout(holder); box.setContentsMargins(4,2,8,2); box.addWidget(QtWidgets.QLabel(title)); value=QtWidgets.QLabel('-'); value.setStyleSheet('font-size:19px;font-weight:600;color:#1f6f5f;'); box.addWidget(value); self.metrics[key]=value; mg.addWidget(holder,i//3,i%3)
        right.addLayout(mg)
        self.buffer_check=QtWidgets.QLabel('Buffer safety: not evaluated'); self.buffer_check.setWordWrap(True); right.addWidget(self.buffer_check)
        self.result_tabs=QtWidgets.QTabWidget(); right.addWidget(self.result_tabs,1); self.curves={}; self.plots={}; self.legends={}
        self._add_plot_page('Control',[
            ('Power','W',[('load_W','Actual load','#888888'),('source_W','Actual source','#1f6f5f'),('actual_pset_W','Source setpoint','#333333')]),
            ('Referee buffer','J',[('energy_J','Buffer','#1f6f5f'),('received_buffer_J','Received buffer','#888888')]),
            ('Capacitor voltage','V',[('vcap_V','Capacitor','#1f6f5f')])])
        self.target_line=pg.InfiniteLine(30,angle=0,pen=pg.mkPen('#444444',style=QtCore.Qt.DotLine),label='Target {value:g} J',labelOpts={'position':.9,'color':'#444444'})
        self.plots['Referee buffer'].addItem(self.target_line)
        self._add_plot_page('Calibration',[
            ('Charge gain','ratio',[('gain_pos','Learned','#1f6f5f')]),('Discharge gain','ratio',[('gain_neg','Learned','#1f6f5f')]),
            ('Charge offset','A',[('offset_pos_A','Learned','#1f6f5f')]),('Discharge offset','A',[('offset_neg_A','Learned','#1f6f5f')])],columns=2)
        for title,key in [('Charge gain','gain_pos'),('Discharge gain','gain_neg'),('Charge offset','offset_pos_A'),('Discharge offset','offset_neg_A')]:
            plot=self.plots[title]; self.truth_curves[key]=plot.plot(name='Injected (simulation)',pen=pg.mkPen('#333333',width=1,style=QtCore.Qt.DotLine))
            if key=='gain_pos': self.legends[title].addItem(self.truth_curves[key],'Injected (simulation)')
            self.frozen_curves[key]=plot.plot(pen=pg.mkPen('#888888',width=1.5,style=QtCore.Qt.DashLine))
        self._add_plot_page('Learning',[
            ('Accepted learning windows','count',[('windows_pos','Charge','#1f6f5f'),('windows_neg','Discharge','#555555')]),
            ('Estimated observation uncertainty','J',[('learning_sigma_J','Estimated sigma','#1f6f5f')]),
            ('Switching enable','0/1',[('observed_swen','SWEN','#1f6f5f')])])
        self._add_plot_page('Retention',[
            ('Gain movement after calibration','percentage points',[('gain_shift_pp','Online','#1f6f5f')]),
            ('Offset movement after calibration','mA',[('offset_shift_mA','Online','#1f6f5f')])])
        self.retention_frozen={key:self.plots[title].plot(pen=pg.mkPen('#888888',width=1.5,style=QtCore.Qt.DashLine)) for key,title in [('gain_shift_pp','Gain movement after calibration'),('offset_shift_mA','Offset movement after calibration')]}
        self.details=QtWidgets.QTreeWidget(); self.details.setHeaderLabels(['Run detail','Value']); self.details.setColumnWidth(0,250); self.result_tabs.addTab(self.details,'Run details')
        self.result_tabs.setTabEnabled(1,False); self.result_tabs.setTabEnabled(2,False); self.result_tabs.setTabEnabled(3,False)
        self.result_tabs.currentChanged.connect(self._view_changed)
        split.addWidget(results); split.setStretchFactor(0,0); split.setStretchFactor(1,1); split.setSizes([340,1000])
        self.sim_progress=QtWidgets.QProgressBar(); self.sim_progress.setRange(0,100); self.sim_progress.setValue(0); self.sim_progress.setFixedHeight(18); layout.addWidget(self.sim_progress)
        self.status=QtWidgets.QLabel('Simulation only - no hardware writes'); self.status.setWordWrap(True); self.status.setOpenExternalLinks(True); layout.addWidget(self.status)
        self.case_selector.currentIndexChanged.connect(self.load_selected_case); self.mode.currentIndexChanged.connect(self._algorithm_changed)
        self.case_selector.setCurrentIndex(self.case_selector.findData('startup_reversals')); self.load_selected_case()

    def _add_plot_page(self,name,specs,columns=1):
        graph=pg.GraphicsLayoutWidget(); graph.setBackground('w'); graph.setMinimumWidth(300); self.graphs[name]=graph; self.result_tabs.addTab(graph,name)
        self._plot_specs[name]=specs
        shared=None
        if name in ('Calibration','Retention'):
            shared=pg.LegendItem(colCount=3,labelTextColor='#333333',labelTextSize='9pt')
            shared.layout.setContentsMargins(4,2,4,2); shared.setMaximumHeight(26)
            graph.addItem(shared,row=0,col=0,colspan=columns); graph.ci.layout.setRowStretchFactor(0,0)
        first=None
        for i,(title,unit,series) in enumerate(specs):
            if shared is not None:
                legend=shared; plotrow=1+i//columns
            else:
                legend=pg.LegendItem(colCount=3,labelTextColor='#333333',labelTextSize='9pt'); legend.layout.setContentsMargins(4,2,4,2); legend.setMaximumHeight(26)
                graph.addItem(legend,row=2*(i//columns),col=i%columns); graph.ci.layout.setRowStretchFactor(2*(i//columns),0); plotrow=2*(i//columns)+1
            graph.ci.layout.setRowStretchFactor(plotrow,1)
            plot=graph.addPlot(row=plotrow,col=i%columns,title=title); plot.setTitle(title,color='#333333',size='10pt'); plot.setLabel('left',unit,color='#333333'); plot.setLabel('bottom','Simulation time',units='s',color='#333333')
            for axis in ('left','bottom'):
                plot.getAxis(axis).setTextPen('#444444'); plot.getAxis(axis).setPen('#aaaaaa'); plot.getAxis(axis).enableAutoSIPrefix(False)
            plot.showGrid(y=True,alpha=.12)
            plot.setDownsampling(auto=True,mode='peak'); plot.setClipToView(True)
            if first is not None: plot.setXLink(first)
            else: first=plot
            self.plots[title]=plot; self.legends[title]=legend
            for key,label,color in series:
                self.curves[key]=plot.plot(name=label,pen=pg.mkPen(color,width=1.4))
                if shared is None or i==0: legend.addItem(self.curves[key],label)
        if name=='Control': self.graph=graph

    def _algorithm(self):
        key=self.mode.currentData()
        return ('adaptive','weighted') if key=='adaptive_weighted' else ('adaptive','strict') if key=='adaptive_strict' else (key,'strict')

    def _algorithm_changed(self):
        adaptive=self._algorithm()[0]=='adaptive'; self.learn_gain.setEnabled(adaptive)
        self.compare.setEnabled(self.case_selector.currentData()=='retention' and adaptive)

    def _managed_keys(self):
        return {'duration','initial_buffer','initial_vcap','offsets','seed','learning_observer','activation_policy','learn_gain','initial_learned_gains','initial_learned_offsets','initial_observer_state'}

    def _apply_config(self,cfg):
        self._base_config={**default_settings(),**cfg}; self._loading=True
        names={'Duration (s)':'duration','Initial buffer (J)':'initial_buffer','Initial Vcap (V)':'initial_vcap','Load (W)':'manual_load','Budget (W)':'manual_budget','Vbus (V)':'manual_bus'}
        for name,key in names.items(): self.inputs[name].setValue(self._base_config[key])
        self.inputs['Charge error (A)'].setValue(self._base_config['offsets'][0]); self.inputs['Discharge error (A)'].setValue(self._base_config['offsets'][1]); self.seed.setValue(self._base_config['seed'])
        excluded=self._managed_keys()|{'manual_load','manual_budget','manual_bus'}
        self.config.setPlainText(json.dumps({k:v for k,v in self._base_config.items() if k not in excluded},indent=2)); self._loading=False; self.update_live_inputs()
        manual=self.case_selector.currentData()=='manual'
        for name in ('Load (W)','Budget (W)','Vbus (V)'): self.inputs[name].setEnabled(manual)
        self.compare.setVisible(self.case_selector.currentData()=='retention'); self._algorithm_changed()

    def settings(self):
        values=json.loads(self.config.toPlainText()); values.pop('seed_dac',None)
        unknown=set(values)-set(default_settings())
        if unknown: raise ValueError('Unknown simulator settings: '+', '.join(sorted(unknown)))
        duplicated=set(values)&(self._managed_keys()|{'manual_load','manual_budget','manual_bus'})
        if duplicated: raise ValueError('Use the form controls for: '+', '.join(sorted(duplicated)))
        cfg={**self._base_config,**values}; mode,observer=self._algorithm()
        cfg.update(duration=self.inputs['Duration (s)'].value(),initial_buffer=self.inputs['Initial buffer (J)'].value(),initial_vcap=self.inputs['Initial Vcap (V)'].value(),offsets=[self.inputs['Charge error (A)'].value(),self.inputs['Discharge error (A)'].value()],seed=self.seed.value(),learning_observer=observer,activation_policy='scv2',learn_gain=bool(self.learn_gain.isChecked() and mode=='adaptive'))
        if self.case_selector.currentData()=='manual': cfg.update(manual_load=self.inputs['Load (W)'].value(),manual_budget=self.inputs['Budget (W)'].value(),manual_bus=self.inputs['Vbus (V)'].value())
        cfg.update(initial_learned_gains=[1.,1.],initial_learned_offsets=[0.,0.],initial_observer_state=None)
        if self._seed_state is not None and mode=='adaptive':
            cfg.update(initial_learned_gains=self._seed_state['gains'],initial_learned_offsets=self._seed_state['offsets_A'])
            if observer=='weighted': cfg['initial_observer_state']=self._seed_state.get('observer_state')
        return cfg

    def clear_calibration_seed(self):
        if self.worker is not None: return
        self._seed_state=None; self._seed_name='Firmware defaults'; self.seed_label.setText('Calibration seed: firmware defaults')

    def update_live_inputs(self,*_):
        if len(self.inputs)<3: return
        self._live_inputs=(self.inputs['Vbus (V)'].value(),self.inputs['Load (W)'].value(),self.inputs['Budget (W)'].value())

    def warn(self,exc): QtWidgets.QMessageBox.warning(self,'Test Lab',str(exc))

    def begin_live_capture(self, endpoint):
        """The transport records raw bytes before any UI buffering or discards."""
        import sys
        root=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]
        name='scv2-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.recorder.start(root/'sessions'/name,{
            'source':self.dashboard.transport_combo.currentData(),'endpoint':endpoint,
            'label':'robot','capture':'automatic full ingress',
            'timing':'W1 capture clock when present; otherwise host receive clock'})
        self.status.setText('Full telemetry recording: '+str(self.recorder.path))

    def _view_changed(self, *_):
        self.dirty=True
        if self.isVisible():self.tick(force=True)

    def record(self):
        if self.worker is not None or self.playing or self.dashboard.args.demo:
            self.warn('Stop simulation/playback and use a real telemetry connection before recording.'); return
        if self.dashboard.reader is None:
            self.warn('Connect a telemetry source first.'); return
        directory=QtWidgets.QFileDialog.getExistingDirectory(self,'Choose parent folder for a new session')
        if not directory: return
        try:
            cfg=self.settings()
            self.decoded=[]; self.trace=None
            self.reset_analysis()
            name='scv2-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            self.recorder.start(Path(directory)/name,{'source':self.dashboard.transport_combo.currentData(),
                'endpoint':f'{self.dashboard.tcp_host.text()}:{self.dashboard.tcp_port.value()}' if self.dashboard.using_tcp() else f'UDP :{self.dashboard.udp_port.value()}' if self.dashboard.using_udp() else self.dashboard.selected_port(),
                'config':cfg,'label':'robot','timing':'W1 capture clock when present; otherwise host receive clock'})
            self.status.setText('Recording '+str(self.recorder.path))
        except (ValueError,OSError,TypeError) as exc: self.warn(exc)

    def stop_record(self):
        self.recorder.stop()
        if hasattr(self.recorder,'path'):
            self.status.setText(f'Saved {self.recorder.path} | chunks: {self.recorder.written}; recorder drops: {self.recorder.dropped}; error: {self.recorder.error}')

    def reset_analysis(self):
        if self.worker is not None: return
        self.sim_results=None
        self._telemetry_recent.clear()
        self.rows=deque(maxlen=6000); self.origin=None; self.epoch=None; self.dirty=True; self.controller_state=None
        self.dashboard.clear_graph_history(); self.dashboard.hud_page.reset()
        for curve in (*self.curves.values(),*self.truth_curves.values(),*self.frozen_curves.values(),*self.retention_frozen.values()): curve.setData([],[])
        for key,title in zip(self.frozen_curves,('Charge gain','Discharge gain','Charge offset','Discharge offset')): self.legends[title].removeItem(self.frozen_curves[key])
        for value in self.metrics.values(): value.setText('-')
        self.result_tabs.setTabEnabled(1,False); self.result_tabs.setTabEnabled(2,False); self.result_tabs.setTabEnabled(3,False)
        for plot,item in self.stage_items: plot.removeItem(item)
        self.stage_items=[]; self.details.clear(); self.sim_progress.setValue(0)
        if self.playing: self.playing=False
        self.play_index=0

    def live_sample(self,s,t,epoch=None):
        if self.worker is not None or self.playing or self.dashboard.args.demo: return
        if self.sim_results is not None or (self.rows and 'offset_pos_A' in self.rows[-1]): self.reset_analysis()
        if self.decoded:
            self.decoded=[]; self.trace=None; self.reset_analysis()
        if self.epoch is not None and epoch!=self.epoch: self.reset_analysis()
        self.epoch=epoch
        self.last_live_wall=time.monotonic()
        if not self.recorder.active:
            self._telemetry_recent.append({'time_s':t,'receipt_s':t,'epoch':epoch,'source':'live','sample':dict(s)})
        self.add_measurement(t,s)

    def add_measurement(self,t,s):
        if self.origin is None:
            self.origin=t
            self.result_title.setText('Robot telemetry - passive')
            self.result_context.setText('Reported buffer, load, setpoint and voltage only. Learned calibration is shown in Board calibration when T2 telemetry is present; no desktop learning is applied.')
            self.status.setText('Full telemetry recording: '+str(self.recorder.path) if self.recorder.active else
                'Passive telemetry / recording playback. Calibration plots are available only for simulation.')
        row=measurement_row(t-self.origin,s)
        self.rows.append(row); self.dirty=True

    def open_session(self):
        if self.dashboard.reader is not None or self.recorder.active or self.worker is not None:
            self.warn('Disconnect live input and stop recording/simulation before opening a session.'); return
        directory=QtWidgets.QFileDialog.getExistingDirectory(self,'Open session folder')
        if not directory: return
        try:
            import sys
            app_module=sys.modules[self.dashboard.__class__.__module__]
            metadata,decoded,errors=decode_session(directory,app_module.parse_t1,app_module.NewlineStreamParser,WirelessRecord,WirelessTimeline)
            if not decoded: raise ValueError('No valid T1/T2 samples in session')
            self.loaded_path=Path(directory); self.decoded=decoded
            settings=metadata.get('metadata',{}); values=settings.get('config',default_settings())
            self._recorded_config=values; self.reset_analysis()
            self.status.setText(f'Loaded {len(decoded)} samples | malformed: {errors}; complete: {metadata.get("complete")}; capture drops: {metadata.get("dropped_chunks",0)}. Play to inspect; export analyses the full session.')
            # Choose one uninterrupted clock epoch for counterfactual plant simulation.
            epochs={r['epoch'] for r in decoded}
            longest=max(([r for r in decoded if r['epoch']==e] for e in epochs),key=len)
            start=longest[0]['time_s']; values=[]; times=[]
            for r in longest:
                s=r['sample']; source='uart' if s['decision']==5 else 'can' if s['decision']==4 else None
                # Retain unavailable intervals; never silently bridge them as fresh.
                chosen=source or ('uart' if s['uart_p_valid'] else 'can')
                power_ok=bool(s[chosen+'_p_fresh'] and s[chosen+'_p_valid'])
                energy_ok=bool(source and s[source+'_e_valid'] and s[source+'_e_fresh'] and not (source=='can' and s['can_e_disabled']))
                times.append(r['time_s']-start)
                values.append((s['vb_mV']/1000,s['vb_mV']*s['il_mA']/1e6,s[chosen+'_p'],energy_ok,power_ok,
                    bool(s.get('can_link',s['can_bus'])) if chosen=='can' else True,
                    bool(s['can_swen']) if chosen=='can' and s['can_swen_valid'] else True))
            self.trace=(times,values) if times else None
            self.trace_initial=longest[0]['sample']
        except (ValueError,OSError,KeyError,TypeError) as exc: self.warn(exc)

    def toggle_play(self):
        if not self.decoded or self.dashboard.reader is not None or self.worker is not None: return
        if self.play_index>=len(self.decoded): self.reset_analysis()
        if self.play_index==0:
            self.dashboard.clear_graph_history(); self.dashboard.hud_page.reset()
        self.playing=not self.playing
        if self.playing:
            self.dashboard.adaptive.set_command_enabled(False)
            self.play_wall=time.monotonic(); self.play_receipt=self.decoded[self.play_index]['receipt_s']

    def play_tick(self):
        if not self.playing: return
        target=self.play_receipt+(time.monotonic()-self.play_wall)*self.speed.value()
        count=0
        while self.play_index<len(self.decoded) and self.decoded[self.play_index]['receipt_s']<=target and count<1000:
            record=self.decoded[self.play_index]; self.play_index+=1; count+=1
            if self.epoch is not None and record['epoch']!=self.epoch:
                self.origin=None
                self.dashboard.clear_graph_history(); self.dashboard.hud_page.reset()
            self.epoch=record['epoch']
            self.add_measurement(record['time_s'],record['sample'])
            self.dashboard.record_graph_sample(record['sample'],record['time_s'])
            self.dashboard.consume_sample(record['sample'],record_history=False)
            self.dashboard.connection.setText('REPLAY - recorded telemetry')
            self.dashboard.packet_status.setText('Recorded session; no live connection')
        if self.play_index>=len(self.decoded):
            self.playing=False; self.status.setText('Playback finished. Export to analyse all recorded samples.')

    def start_simulation(self):
        if self.dashboard.reader is not None or self.recorder.active:
            self.warn('Disconnect the live source before starting simulation.'); return
        if self.worker is not None: return
        try:
            cfg=self.settings(); self.reset_analysis(); self.playing=False
            selected=self.case_selector.currentData(); trace=self.trace if selected=='trace' else None
            if selected=='trace' and trace is None: raise ValueError('Open a robot recording in Robot sessions first, then select Recorded robot load trace.')
            if trace:
                cfg['dropout_start']=1e12; cfg['dropout_end']=1e12
                cfg['duration']=min(cfg['duration'],float(trace[0][-1])); cfg['initial_vcap']=self.trace_initial['vc_mV']/1000
            self.last_sim_config=cfg; self.last_run_label=self.case_selector.currentText(); self.last_algorithm_label=self.mode.currentText()
            mode,_=self._algorithm(); comparison=bool(selected=='retention' and mode=='adaptive' and self.compare.isChecked())
            self.worker=SimulationWorker(cfg,mode,lambda:self._live_inputs,trace,experiment='retention' if selected=='retention' else None,compare=comparison)
            self.worker.progress.connect(self.sim_progress.setValue); self.worker.result.connect(self.sim_result)
            self.worker.failed.connect(self.warn); self.worker.finished.connect(self.sim_finished)
            self.sim_progress.setValue(0); self.set_simulation_editable(False); self.worker.start()
            self.result_title.setText('Calculating experiment...')
            self.result_context.setText('Online run + frozen-after-calibration comparison. Both finish before plotting.' if comparison else 'The complete trajectory will be displayed after calculation finishes.')
            self.status.setText('Running '+self.last_run_label+' - '+self.last_algorithm_label)
        except (ValueError,TypeError) as exc: self.worker=None; self.warn(exc)

    def set_simulation_editable(self,enabled):
        for widget in (*self.inputs.values(),self.mode,self.learn_gain,self.config,self.case_selector,self.seed,self.compare,self.advanced): widget.setEnabled(enabled)
        self.run_button.setEnabled(enabled); self.stop_button.setEnabled(not enabled); self.export_button.setEnabled(enabled); self.workspaces.setTabEnabled(1,enabled)
        if enabled:
            manual=self.case_selector.currentData()=='manual'
            for name in ('Load (W)','Budget (W)','Vbus (V)'): self.inputs[name].setEnabled(manual)
            self._algorithm_changed()

    @staticmethod
    def simulation_plot_row(r):
        return {**r,'energy_J':r['buffer_J'],'actual_pset_W':r['pset_W'],'observed_swen':r['swen']}

    def sim_result(self,result):
        self.sim_results=result; self.rows=[self.simulation_plot_row(r) for r in result[0]]
        self.dirty=True; self.sim_progress.setValue(100); self.controller_state=result[2]['controller_state']
        m=result[2]; self.result_title.setText(getattr(self,'last_run_label','Simulation results'))
        cfg=m.get('run_configuration',getattr(self,'last_sim_config',self.settings()))
        self.last_sim_config=cfg
        name=getattr(self,'last_algorithm_label',self.mode.currentText())
        baseline=' - comparison: calibration frozen at 60 s' if m.get('comparison_rows') else ''
        self.result_context.setText(f"{name} - {m.get('activation_policy',cfg['activation_policy'])} - {cfg['duration']:g} s - seed {cfg['seed']}{baseline}. Dotted calibration lines are injected simulation values.")
        self.metrics['buffer'].setText(f"{m['buffer_rmse_J']:.2f} J"); self.metrics['switching'].setText(f"{m['switching_on_s']:.1f} s")
        self.metrics['blocked'].setText(f"{m['voltage_blocked_s']:.1f} s")
        truth=m.get('injected_truth',{'gains':cfg['gains'],'offsets_A':cfg['offsets']}); self._truth=truth
        last=result[0][-1]; errors=[]
        for d,(g,b) in enumerate(zip(truth['gains'],truth['offsets_A'])):
            for i in range(25):
                u=(2+6*i/24)*(1 if d==0 else -1); errors.append((last['gain_pos' if d==0 else 'gain_neg']*u+last['offset_pos_A' if d==0 else 'offset_neg_A']-(g*u+b))**2)
        self.metrics['map'].setText(f"{1000*math.sqrt(sum(errors)/len(errors)):.1f} mA")
        verified = 'buffer_never_zero' in m
        minimum = min(m.get('minimum_buffer_J',float('nan')),m.get('minimum_referee_buffer_J',float('nan')))
        self.metrics['minimum'].setText(f"{minimum:.3f} J" if verified else 'Not measured')
        self.metrics['zero'].setText(f"{max(m['buffer_empty_s'],m['referee_buffer_empty_s']):.4f} s" if verified else 'Not measured')
        for key in ('minimum','zero'):
            self.metrics[key].setStyleSheet('font-size:19px;font-weight:600;color:'+('#1f6f5f;' if verified and m['buffer_never_zero'] else '#a33a2b;'))
            self.metrics[key].setToolTip('Full physics-rate check of both ideal and referee buffers, including intervals between plot samples.')
        self.buffer_check.setText(('PASS: buffer stayed above zero at every physics step.' if m['buffer_never_zero'] else
            f"FAIL: buffer reached zero. First ideal/referee hit: {m['first_buffer_zero_s']} / {m['first_referee_buffer_zero_s']} s.")
            if verified else 'Buffer minimum was not measured in this historical result.')
        self.buffer_check.setStyleSheet('color:'+('#1f6f5f;' if verified and m['buffer_never_zero'] else '#a33a2b;'))

        self.target_line.setValue(m['target_energy_J']); self.result_tabs.setTabEnabled(1,True); self.result_tabs.setTabEnabled(2,True)
        retention=bool(m.get('stages') and self.rows[-1]['time_s']>=60)
        self.result_tabs.setTabEnabled(3,retention)
        if retention:
            self._add_retention_values(self.rows)
        for plot,item in self.stage_items: plot.removeItem(item)
        self.stage_items=[]
        for plot in self.plots.values():
            for i,stage in enumerate(m.get('stages',[])):
                if i%2:
                    region=pg.LinearRegionItem((stage['start_s'],stage['end_s']),movable=False,brush=pg.mkBrush(128,128,128,12),pen=pg.mkPen(None))
                    region.setZValue(-10); region.setToolTip(stage['label']); plot.addItem(region,ignoreBounds=True); self.stage_items.append((plot,region))
            if m.get('stages'):
                line=pg.InfiniteLine(60,angle=90,pen=pg.mkPen('#777777',style=QtCore.Qt.DotLine))
                plot.addItem(line,ignoreBounds=True); self.stage_items.append((plot,line))
        self.details.clear()
        def group(title,values):
            parent=QtWidgets.QTreeWidgetItem([title,'']); self.details.addTopLevelItem(parent)
            for key,value in values.items(): QtWidgets.QTreeWidgetItem(parent,[str(key),json.dumps(value) if isinstance(value,(dict,list,tuple)) else str(value)])
            parent.setExpanded(title in ('Results','Stages'))
        group('Results',{k:v for k,v in m.items() if k not in ('comparison_rows','comparison_summary','run_configuration','controller_state','stages','checkpoints')})
        if m.get('stages'): group('Stages',{s['label']:f"{s['start_s']:g}-{s['end_s']:g} s" for s in m['stages']})
        if m.get('checkpoints'): group('Stage metrics',{c['label']:c for c in m['checkpoints']})
        group('Effective configuration',cfg)
        self.status.setText('Complete. All graphs and exported results use this run. Map error evaluates the simulated affine map over +/-2 to 8 A; it is separate from buffer tracking error.')

    def sim_finished(self):
        self.worker=None; self.set_simulation_editable(True)
        if self.sim_results is not None: self.tick(force=True)
        else:
            self.result_title.setText('Run cancelled or failed'); self.result_context.setText('No partial trajectory is presented as a completed run.'); self.status.setText('Ready for another run.')

    def stop_simulation(self):
        if self.worker is not None: self.worker.stop_event.set()

    def load_noisy_preset(self):
        self.case_selector.setCurrentIndex(self.case_selector.findData('alternating_both'))
        self.load_selected_case()

    def enable_weighted_observer(self):
        if self.worker is None: self.mode.setCurrentIndex(self.mode.findData('adaptive_weighted'))

    def load_selected_case(self):
        if self.worker is not None: return
        selected=self.case_selector.currentData()
        if selected=='retention':
            cfg=load_case_settings('startup_reversals'); cfg['duration']=210
            note='One continuous run: calibrate 60 s, then idle, changing loads, noise and dropouts. Optional matched frozen-calibration comparison.'
        elif selected in ('manual','trace'):
            cfg=default_settings(); cfg.update(profile='manual',duration=60)
            note='Set steady load, budget and bus voltage in Advanced settings.' if selected=='manual' else 'Open a robot recording in Robot sessions. Its measured load/budget drives a new simulated plant; recorded energy is not used to train.'
        else:
            cfg=load_case_settings(selected)
            note='Preset applies immediately. Your algorithm and imported calibration stay selected. Both physical and sensing noise are included.'
        self._apply_config(cfg); self.experiment_note.setText(note)

    def load_controller_state(self):
        if self.worker is not None: return
        file,_=QtWidgets.QFileDialog.getOpenFileName(self,'Load simulator controller state','','JSON (*.json)')
        if not file: return
        try:
            state=json.loads(Path(file).read_text(encoding='utf-8'))
            if state.get('format')!='scv2-simulator-controller-state-v1' or not state.get('learning_active'):
                raise ValueError('Choose a saved adaptive simulator controller state')
            cfg=self.settings()
            gains,offsets=state['gains'],state['offsets_A']
            if len(gains)!=2 or len(offsets)!=2 or any(not math.isfinite(v) or not .8<=v<=1.2 for v in gains) or any(not math.isfinite(v) or abs(v)>cfg['max_offset'] for v in offsets):
                raise ValueError('Saved simulator state exceeds configured learning bounds')
            self._seed_state=state; self._seed_name=Path(file).name
            observer=state.get('learning_observer','strict')
            self.mode.setCurrentIndex(self.mode.findData('adaptive_weighted' if observer=='weighted' else 'adaptive_strict'))
            self.seed_label.setText('Calibration seed: '+self._seed_name)
            self.status.setText('Imported calibration and its evidence will seed the next run; selecting a waveform keeps this seed.')
        except (ValueError,OSError,KeyError,TypeError) as exc: self.warn(exc)

    def export(self):
        directory=QtWidgets.QFileDialog.getExistingDirectory(self,'Choose export parent folder')
        if not directory: return
        if self.worker is not None:
            self.warn('Stop simulation before exporting its complete results.'); return
        try:
            out=Path(directory)/('analysis-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')); out.mkdir()
            if self.sim_results is None:
                import sys
                module=sys.modules[self.dashboard.__class__.__module__]
                stats={};capture_meta=None
                if self.decoded:
                    records=iter(self.decoded);source='loaded recording'
                elif hasattr(self.recorder,'path'):
                    snapshot=self.recorder.snapshot(out/'raw_session')
                    capture_meta=json.loads((snapshot/'session.json').read_text(encoding='utf-8'))
                    records=iter_decoded_session(snapshot,module.parse_t1,module.NewlineStreamParser,
                        WirelessRecord,WirelessTimeline,stats);source='full ingress snapshot'
                else:
                    records=iter(self._telemetry_recent);source='bounded fallback; start a connection for full capture'
                stats.update(export_telemetry(out,records,[f.name for f in module.T2_FIELDS]))
                stats.update(source=source,capture=capture_meta)
                (out/'export_info.json').write_text(json.dumps(stats,indent=2),encoding='utf-8')
                self.status.setText(f"Exported {stats['samples']:,} full telemetry samples to {out}. Recording continues if active.")
                return
            rows=list(self.rows)
            save_csv(out/'measurements.csv',rows)
            if self.sim_results is not None:
                (out/'simulation_config.json').write_text(json.dumps(self.last_sim_config,indent=2))
                save_csv(out/'simulation.csv',self.sim_results[0])
                summary={k:v for k,v in self.sim_results[2].items() if k!='comparison_rows'}
                (out/'simulation_summary.json').write_text(json.dumps(summary,indent=2))
                (out/'controller_state.json').write_text(json.dumps(self.controller_state,indent=2))
                if self.sim_results[2].get('comparison_rows'): save_csv(out/'frozen_comparison.csv',self.sim_results[2]['comparison_rows'])
                self.tick(force=True)
                from pyqtgraph.exporters import ImageExporter
                images={}
                for name,graph in self.graphs.items():
                    if name=='Retention' and not self.result_tabs.isTabEnabled(3): continue
                    filename=name.lower()+'.png'; exporter=ImageExporter(graph.scene()); exporter.parameters()['width']=1600; exporter.export(str(out/filename)); images[name]=filename
                from lab_results import write_report
                write_report(out,summary,self.last_sim_config,self.result_title.text(),self.result_context.text(),images)
                self.status.setText('Exported data, calibration and matching plots. <a href="'+QtCore.QUrl.fromLocalFile(str(out/'report.html')).toString()+'">Open this run report</a>')
            else: self.status.setText('Exported '+str(out))
        except (ValueError,OSError,TypeError) as exc: self.warn(exc)

    def tick(self, force=False):
        if self.recorder.active and self.recorder.error: self.status.setText('RECORDING ERROR: '+self.recorder.error)
        if self.worker is not None or (not self.dirty and not force): return
        name=self.result_tabs.tabText(self.result_tabs.currentIndex())
        if not force and (not self.isVisible() or name not in self._plot_specs or not self.dashboard.live_plots.isChecked()): return
        if name not in self._plot_specs and self.sim_results is None:return
        self.dirty=False
        if self.sim_results is not None and force:
            for curve in (*self.curves.values(),*self.truth_curves.values(),*self.frozen_curves.values(),*self.retention_frozen.values()):
                curve.setDownsampling(ds=1,auto=False);curve.setClipToView(False)
        if self.sim_results is None and self.rows:
            cutoff=self.rows[-1]['time_s']-60.0
            rows=list(takewhile(lambda r:r['time_s']>=cutoff,reversed(self.rows)));rows.reverse()
        else: rows=list(self.rows)
        if not rows: return
        times=[r['time_s'] for r in rows]
        keys=self.curves if force and self.sim_results is not None else [key for _,_,series in self._plot_specs[name] for key,_,_ in series]
        for key in keys:self.curves[key].setData(times,[r.get(key,float('nan')) for r in rows])
        if self.sim_results is None:
            for title,_,_ in self._plot_specs[name]:
                self.plots[title].setXRange(times[0],max(times[-1],times[0]+.01),padding=.01)
        if self.sim_results is not None and force:
            summary=self.sim_results[2]; truth=self._truth
            frozen=summary.get('comparison_rows',[])
            for i,key in enumerate(('gain_pos','gain_neg','offset_pos_A','offset_neg_A')):
                value=(truth['gains'] if i<2 else truth['offsets_A'])[i%2]
                self.truth_curves[key].setData([times[0],times[-1]],[value,value])
                curve=self.frozen_curves[key]; title=('Charge gain','Discharge gain','Charge offset','Discharge offset')[i]; legend=self.legends[title]
                if key=='gain_pos': legend.removeItem(curve)
                if frozen:
                    curve.setData([r['time_s'] for r in frozen],[r[key] for r in frozen])
                    if key=='gain_pos': legend.addItem(curve,'Frozen after 60 s')
                else: curve.setData([],[])
            for plot in self.plots.values(): plot.setXRange(times[0],max(times[-1],times[0]+.01),padding=.01)
            for key,title in [('gain_shift_pp','Gain movement after calibration'),('offset_shift_mA','Offset movement after calibration')]:
                curve=self.retention_frozen[key]; legend=self.legends[title]
                if key=='gain_shift_pp': legend.removeItem(curve)
                if frozen and times[-1]>=60:
                    derived=[dict(r) for r in frozen]; self._add_retention_values(derived)
                    curve.setData([r['time_s'] for r in derived],[r.get(key,float('nan')) for r in derived])
                    if key=='gain_shift_pp': legend.addItem(curve,'Frozen after 60 s')
                else: curve.setData([],[])
                if times[-1]>=60: self.plots[title].setXRange(60,times[-1],padding=.01)

    @staticmethod
    def _add_retention_values(rows):
        reference=next(r for r in reversed(rows) if r['time_s']<60)
        for r in rows:
            r['gain_shift_pp']=float('nan'); r['offset_shift_mA']=float('nan')
            if r['time_s']>=60:
                r['gain_shift_pp']=100*max(abs(r[k]-reference[k]) for k in ('gain_pos','gain_neg'))
                r['offset_shift_mA']=1000*max(abs(r[k]-reference[k]) for k in ('offset_pos_A','offset_neg_A'))

    def shutdown(self):
        self.playing=False; self.timer.stop(); self.play_timer.stop(); self.recorder.stop()
        if self.worker is not None:
            self.worker.stop_event.set(); self.worker.wait(5000)
