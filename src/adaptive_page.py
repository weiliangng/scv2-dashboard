"""Reported controller state only; no fitting or control calculations in the UI."""
from collections import deque
import time
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets
from readonly_diagnostics import evidence_text


class AdaptivePage(QtWidgets.QWidget):
    def __init__(self,save_callback,live_plot_enabled=lambda:True,operation_callback=None,pi_callback=None):
        super().__init__()
        self.live_plot_enabled=live_plot_enabled
        layout=QtWidgets.QVBoxLayout(self)
        title=QtWidgets.QLabel('Board calibration and packet holdover');title.setStyleSheet('font-size:18px;font-weight:600');layout.addWidget(title)
        self.summary=QtWidgets.QLabel('Waiting for T2 telemetry. T1 firmware does not report learned calibration.');self.summary.setWordWrap(True);layout.addWidget(self.summary)
        self.values={};grid=QtWidgets.QGridLayout();layout.addLayout(grid)
        specs=[('link','CAN link'),('feedback','Feedback state'),('budget','Held budget'),('pi','PI trim / integral'),
            ('charge','Charge gain / offset'),('discharge','Discharge gain / offset'),
            ('applied_p','Applied charge A / B'),('applied_n','Applied discharge A / B'),
            ('version','Applied map version'),('checkpoint','EEPROM checkpoint'),('windows','Accepted windows + / -'),('uncertainty','Window uncertainty')]
        for i,(key,label) in enumerate(specs):
            box=QtWidgets.QVBoxLayout();box.addWidget(QtWidgets.QLabel(label));value=QtWidgets.QLabel('Not reported')
            value.setStyleSheet('font-size:15px;color:#1f6f5f;');box.addWidget(value);self.values[key]=value
            grid.addLayout(box,i//4,i%4)
        self.evidence=QtWidgets.QLabel();self.evidence.setWordWrap(True)
        self.evidence.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.evidence)
        self.clear_diagnostics()
        bar=QtWidgets.QHBoxLayout()
        self.pi_button=QtWidgets.QPushButton('PI: not reported')
        self.pi_button.setToolTip('Toggle board PI correction. Learning stays active; integral resets. Defaults on after board reset.')
        self.pi_button.setEnabled(False)
        if pi_callback is not None:self.pi_button.clicked.connect(pi_callback)
        bar.addWidget(self.pi_button)
        self.calibration_menu=QtWidgets.QToolButton();self.calibration_menu.setText('Calibration...')
        self.calibration_menu.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        menu=QtWidgets.QMenu(self.calibration_menu)
        self.reset=menu.addAction('Reset learned calibration and history')
        self.save_local=menu.addAction('Save calibration map to file...')
        self.load_local=menu.addAction('Load calibration map from file...')
        menu.addSeparator();self.save=menu.addAction('Save checkpoint to board')
        self.save.triggered.connect(save_callback)
        if operation_callback is not None:
            self.reset.triggered.connect(lambda:operation_callback('reset'))
            self.save_local.triggered.connect(lambda:operation_callback('export'))
            self.load_local.triggered.connect(lambda:operation_callback('load'))
        self.calibration_menu.setMenu(menu);self.calibration_menu.setEnabled(False);bar.addWidget(self.calibration_menu)
        note=QtWidgets.QLabel('USB COM only. Reset/load require DC bus off and clear learning history. Map files contain the four parameters; reset/load also save to the board.');note.setWordWrap(True);bar.addWidget(note,1);layout.addLayout(bar)
        self.operation=QtWidgets.QLabel('Connect through USB COM to manage this board\'s learned calibration.')
        self.operation.setWordWrap(True);self.operation.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse);layout.addWidget(self.operation)
        self.graph=pg.GraphicsLayoutWidget();self.graph.setBackground('w');layout.addWidget(self.graph,1)
        self.curves={}
        for row,(title,unit,keys) in enumerate([('Reported gains','ratio',('gain_p_ppm','gain_n_ppm')),('Reported offsets','A',('offset_p_uA','offset_n_uA'))]):
            legend=pg.LegendItem(colCount=2,labelTextColor='#333333');self.graph.addItem(legend,row=row*2,col=0)
            plot=self.graph.addPlot(row=row*2+1,col=0,title=title);plot.setLabel('left',unit);plot.setLabel('bottom','Board time',units='s');plot.showGrid(y=True,alpha=.12);plot.setDownsampling(auto=True,mode='peak');plot.setClipToView(True)
            for key,color,label in zip(keys,('#1f6f5f','#777777'),('Charge','Discharge')):
                curve=plot.plot(pen=pg.mkPen(color,width=1.5));self.curves[key]=curve;legend.addItem(curve,label)
        self.history=deque(maxlen=6000);self.last_ms=None;self.reported=False;self.command_enabled=False;self.dirty=False
        self.sample={};self.sample_at=None;self.busy=False
        self._update_actions()
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.render_plots);self.timer.start(500)

    def set_command_enabled(self,enabled):
        self.command_enabled=enabled;self._update_actions()

    def clear_diagnostics(self):
        self.diagnostics=None;self.diagnostics_at=None
        self.evidence.setText('D1 evidence not received. Parameter values alone cannot establish gain identification or settling.')

    def set_diagnostics(self,diagnostics,received_at):
        self.diagnostics=diagnostics;self.diagnostics_at=received_at
        self._render_evidence()

    def _render_evidence(self):
        if self.diagnostics is None:return
        d=self.diagnostics;age=max(0,time.monotonic()-self.diagnostics_at)
        stale=age>3
        self.evidence.setText(f"{'STALE - ' if stale else ''}Board {d['uid']}; build {d['build_tag']}; D1 received {age:.1f} s ago. " + evidence_text(d))
        self.evidence.setStyleSheet('color:#b45309;' if stale else 'color:#334155;')
        self.evidence.setToolTip(f"Last residual {d['residual_mJ']} mJ; sigma {d['sigma_mJ']} mJ; weight {d['weight_ppm']}/1e6 J^-2. "
            f"Window {d['window_ms']} ms; minimum on-time {d['min_on_us']} us; maximum equivalent uncertainty {d['max_sigma_uA']} uA. "
            'The rejection describes the last completed attempt, not every current learning gate. Wireless delivery age is unknown.')

    def sample_fresh(self):
        return self.reported and self.sample_at is not None and time.monotonic()-self.sample_at<2

    def _update_actions(self):
        enabled=self.command_enabled and self.sample_fresh() and not self.busy
        supported=self.sample_fresh() and bool(self.sample.get('learn_flags',0)&256)
        pi_on=bool(self.sample.get('learn_flags',0)&512)
        self.pi_button.setText(('PI ON — turn off' if pi_on else 'PI OFF — turn on') if supported else 'PI: not reported')
        self.pi_button.setEnabled(enabled and supported)
        self.calibration_menu.setEnabled(enabled)
        self.save.setEnabled(enabled);self.save_local.setEnabled(enabled)
        changing=enabled and bool(self.sample.get('uvlo')) and not self.sample.get('swen_out')
        self.reset.setEnabled(changing);self.load_local.setEnabled(changing)
        for action in (self.reset,self.load_local):
            action.setToolTip('Requires fresh USB telemetry, DC bus off (UVLO), and switching off.')

    def set_operation(self,text,busy=False,error=False):
        self.busy=busy;self.operation.setText(text)
        self.operation.setStyleSheet('color:#b91c1c;' if error else 'color:#1f6f5f;')
        self._update_actions()

    def set_sample(self,s):
        if 'algo' not in s:
            self.reported=False;self.sample={};self._update_actions()
            self.summary.setText('T1 telemetry: learned map is not reported by this firmware.');return
        self.reported=True;self.sample=dict(s);self.sample_at=time.monotonic();self._update_actions()
        flags=s['learn_flags'];phase=s['feedback']
        names=('Link/source unavailable','Fresh feedback','Startup default','Packets missing: holding budget','Energy intentionally disabled','Command explicitly disabled')
        self.values['link'].setText('HEALTHY' if s['can_link'] else 'DOWN / NO LINK')
        self.values['feedback'].setText(names[phase] if phase<len(names) else str(phase))
        self.values['budget'].setText(f"{s['held_budget_mW']/1000:.1f} W")
        self.values['pi'].setText(f"{s['pi_trim_mW']/1000:.2f} / {s['pi_z_mW']/1000:.2f} W")
        for key,g,b in [('charge','gain_p_ppm','offset_p_uA'),('discharge','gain_n_ppm','offset_n_uA')]:
            self.values[key].setText(f"{s[g]/1e6:.6f} / {s[b]/1e6:+.6f} A")
        for key,a,b in [('applied_p','a_p_mcount','b_p_mcount'),('applied_n','a_n_mcount','b_n_mcount')]:
            self.values[key].setText(f"{s[a]/1000:.3f} / {s[b]/1000:+.3f}")
            self.values[key].setToolTip('A in DAC counts; B in DAC counts/A. These are the coefficients reported as applied on the board.')
        self.values['version'].setText(str(s['map_ver']))
        state='SAVE FAILED' if flags&32 else 'Save queued' if flags&8 else 'Dirty / pending' if flags&2 else 'Saved' if s['checkpoint_gen'] else 'Not saved'
        self.values['checkpoint'].setText(f"{state}; generation {s['checkpoint_gen']}"+(' (boot restored)' if flags&4 else ''))
        self.values['windows'].setText(f"{s['windows_p']} / {s['windows_n']} ({s['learn_accept']} observations)")
        self.values['uncertainty'].setText(f"Last {s['sigma_mJ']/1000:.3f} J; rejected {s['learn_reject']} since init")
        algorithm=('Legacy','PI','Adaptive')[min(2,s['algo'])]
        age='never received' if s['cmd_age_ms']==0xffffffff else f"{s['cmd_age_ms']} ms old"
        self.summary.setText(f"{algorithm}; {names[phase] if phase<len(names) else phase}. CAN command {age}. "
            f"Learning {'armed' if flags&1 else 'held'}; PI {'OFF' if flags&256 and not flags&512 else 'active' if flags&64 else 'held'}; "
            f"SWEN {'ON' if s['swen_out'] else 'OFF'}. Data are reported by the board.")
        self.observe_sample(s)

    def observe_sample(self,s):
        if 'controller_ms' not in s:return
        ms=s['controller_ms']
        if ms==self.last_ms:return
        if self.last_ms is not None and ms<self.last_ms:self.history.clear()
        self.last_ms=ms;self.history.append((ms*.001,*[s[k]/1e6 for k in self.curves]));self.dirty=True

    def render_plots(self,force=False):
        self._update_actions()
        self._render_evidence()
        if not self.isVisible() or (not force and (not self.dirty or not self.live_plot_enabled())):return
        self.dirty=False
        rows=list(self.history);times=[r[0] for r in rows]
        for i,curve in enumerate(self.curves.values()):curve.setData(times,[r[i+1] for r in rows])
