"""Reported controller state only; no fitting or control calculations in the UI."""
from collections import deque
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets


class AdaptivePage(QtWidgets.QWidget):
    def __init__(self,save_callback,live_plot_enabled=lambda:True):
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
        bar=QtWidgets.QHBoxLayout();self.save=QtWidgets.QPushButton('Save learned checkpoint');self.save.setEnabled(False)
        self.save.clicked.connect(save_callback);bar.addWidget(self.save)
        note=QtWidgets.QLabel('Writes wait for a quiet SWEN-off window. A dirty map has newer RAM data than the saved checkpoint.');note.setWordWrap(True);bar.addWidget(note,1);layout.addLayout(bar)
        self.graph=pg.GraphicsLayoutWidget();self.graph.setBackground('w');layout.addWidget(self.graph,1)
        self.curves={}
        for row,(title,unit,keys) in enumerate([('Reported gains','ratio',('gain_p_ppm','gain_n_ppm')),('Reported offsets','A',('offset_p_uA','offset_n_uA'))]):
            legend=pg.LegendItem(colCount=2,labelTextColor='#333333');self.graph.addItem(legend,row=row*2,col=0)
            plot=self.graph.addPlot(row=row*2+1,col=0,title=title);plot.setLabel('left',unit);plot.setLabel('bottom','Board time',units='s');plot.showGrid(y=True,alpha=.12);plot.setDownsampling(auto=True,mode='peak');plot.setClipToView(True)
            for key,color,label in zip(keys,('#1f6f5f','#777777'),('Charge','Discharge')):
                curve=plot.plot(pen=pg.mkPen(color,width=1.5));self.curves[key]=curve;legend.addItem(curve,label)
        self.history=deque(maxlen=6000);self.last_ms=None;self.reported=False;self.command_enabled=False;self.dirty=False
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.render_plots);self.timer.start(500)

    def set_command_enabled(self,enabled):
        self.command_enabled=enabled;self.save.setEnabled(enabled and self.reported)

    def set_sample(self,s):
        if 'algo' not in s:
            self.reported=False;self.save.setEnabled(False)
            self.summary.setText('T1 telemetry: learned map is not reported by this firmware.');return
        self.reported=True;self.save.setEnabled(self.command_enabled)
        flags=s['learn_flags'];phase=s['feedback']
        names=('Link/source unavailable','Fresh feedback','Startup default','Packets missing: holding budget','Energy intentionally disabled','Command explicitly disabled')
        self.values['link'].setText('HEALTHY' if s['can_link'] else 'DOWN / UNPROVEN')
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
        self.values['uncertainty'].setText(f"Last {s['sigma_mJ']/1000:.3f} J; rejected {s['learn_reject']} since boot")
        algorithm=('Legacy','PI','Adaptive')[min(2,s['algo'])]
        age='never received' if s['cmd_age_ms']==0xffffffff else f"{s['cmd_age_ms']} ms old"
        self.summary.setText(f"{algorithm}; {names[phase] if phase<len(names) else phase}. CAN command {age}. "
            f"Learning {'armed' if flags&1 else 'held'}; PI {'active' if flags&64 else 'held'}; "
            f"SWEN {'ON' if s['swen_out'] else 'OFF'}. Data are reported by the board.")
        self.observe_sample(s)

    def observe_sample(self,s):
        if 'controller_ms' not in s:return
        ms=s['controller_ms']
        if ms==self.last_ms:return
        if self.last_ms is not None and ms<self.last_ms:self.history.clear()
        self.last_ms=ms;self.history.append((ms*.001,*[s[k]/1e6 for k in self.curves]));self.dirty=True

    def render_plots(self,force=False):
        if not self.isVisible() or (not force and (not self.dirty or not self.live_plot_enabled())):return
        self.dirty=False
        rows=list(self.history);times=[r[0] for r in rows]
        for i,curve in enumerate(self.curves.values()):curve.setData(times,[r[i+1] for r in rows])
