"""L1 local-estimator diagnostics. MCU quantities only; no desktop fitting."""
from collections import deque
import math
import re
import time
from PySide6 import QtCore, QtWidgets
import pyqtgraph as pg

FIELDS = ('controller_ms direction status locked wall_mask p1_samples p2_samples lock_fail '
          'r1_ppm r2_ppm sigma_uA bias_uA huber_rate_ppm solve_rejects collapse_rejects '
          'r_min_ppm envelope_count relock_active relock_done relock_count '
          'dac_std_mcount n_eff_milli fit_rmse_uA dbic1_milli dbic2_milli '
          'r_lock_lo_ppm r_lock_hi_ppm y_pred_uA innovation_uA huber_weight_ppm '
          'slope_ratio_ppm dac_ff_mcount ff_trim_mcount ff_used work_max_cycles '
          'missed_ticks sample_ms gate_guard gate_swen gate_slew gate_rail gate_current gate_cv '
          'theta0_u theta1_u theta2_u theta3_u theta4_u theta5_u theta6_u').split()
UNSIGNED = set(FIELDS[:8]) | set(('solve_rejects collapse_rejects envelope_count relock_active '
    'relock_done relock_count ff_used work_max_cycles missed_ticks sample_ms '
    'gate_guard gate_swen gate_slew gate_rail gate_current gate_cv').split())
INVALID = -2147483648
STATUS = ('Gated', 'Collecting initial sweep', 'Waiting for shared scratchpad',
          'Locked now', 'Online update', 'Low-r collapse rejected', 'Relocked now')
FAIL = ('No scratchpad', 'Few bins', 'Few samples', 'Low effective count',
        'Missing low-r span', 'Missing high-r span', 'Few low-r samples',
        'Few high-r samples', 'Insufficient DAC variation', 'Invalid base slope',
        'No valid candidate', 'Waiting for expanded sweep')

def parse_l1(line):
    values = line.strip().split(',')
    if values[0] != 'L1': return None
    if len(values) != len(FIELDS)+1: raise ValueError('L1 field count mismatch')
    result = {}
    for key, text in zip(FIELDS, values[1:], strict=True):
        if not re.fullmatch(r'[0-9]+' if key in UNSIGNED else r'-?[0-9]+', text):
            raise ValueError(f'L1 invalid {key}')
        value = int(text)
        low, high = (0, 0xffffffff) if key in UNSIGNED else (-2147483648, 2147483647)
        if not low <= value <= high: raise ValueError(f'L1 out of range {key}')
        result[key] = value
    if result['direction'] > 1 or result['status'] > 6 or result['wall_mask'] > 3:
        raise ValueError('L1 invalid state')
    if any(result[k] > 1 for k in ('locked', 'relock_active', 'relock_done', 'ff_used')):
        raise ValueError('L1 invalid boolean')
    return result

class Lt8708Page(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        self.note = QtWidgets.QLabel('LT8708 local DAC/current model + referee power correction. '
            'Charge = 1, discharge = 0. Local lock and power-correction qualification are separate. '
            'Feedforward/trim and gate totals refer to the active converter, not two simultaneous converters. '
            'Use matching LT8708 candidate firmware; Setup still offers the published firmware bundle. The Test Lab retains the earlier controller simulation.')
        self.note.setWordWrap(True); layout.addWidget(self.note)
        self.summary = QtWidgets.QLabel('Waiting for L1 diagnostics (one snapshot per direction per second).')
        self.summary.setWordWrap(True); layout.addWidget(self.summary)
        self.table = QtWidgets.QTableWidget(len(FIELDS)-1, 3)
        self.table.setHorizontalHeaderLabels(('Metric (wire units)', 'Discharge', 'Charge'))
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, key in enumerate(k for k in FIELDS if k != 'direction'):
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(key))
            for col in (1, 2): self.table.setItem(row, col, QtWidgets.QTableWidgetItem('Not reported'))
        layout.addWidget(self.table, 2)
        self.graph = pg.GraphicsLayoutWidget(); layout.addWidget(self.graph, 1)
        self.curves = {}
        for col, (title, key, divisor) in enumerate((('Residual scale (A)', 'sigma_uA', 1e6),
            ('Residual bias (A)', 'bias_uA', 1e6), ('Recent outlier fraction', 'huber_rate_ppm', 1e6))):
            plot = self.graph.addPlot(row=0, col=col, title=title); plot.showGrid(y=True, alpha=.2)
            plot.setLabel('bottom', 'Board time', units='s'); plot.addLegend()
            for d, color in ((0, '#38bdf8'), (1, '#fb923c')):
                self.curves[d, key] = (plot.plot(pen=color, name=('Discharge', 'Charge')[d]), divisor)
        self.pi_history=deque(maxlen=6000)
        plot=self.graph.addPlot(row=1,col=0,colspan=3,title='Referee PI correction (W) — judge model error alongside this trim')
        plot.setLabel('bottom','Board time',units='s');plot.addLegend();plot.showGrid(y=True,alpha=.2)
        self.pi_curve=plot.plot(pen='#a78bfa',name='PI trim W')
        self.integral_curve=plot.plot(pen='#34d399',name='PI integral W')
        self.pi_summary=QtWidgets.QLabel('Waiting for PI telemetry.');layout.addWidget(self.pi_summary)
        self.samples = {}; self.histories = [deque(maxlen=300), deque(maxlen=300)]
        self.timer = QtCore.QTimer(self); self.timer.timeout.connect(self.refresh); self.timer.start(500)

    def set_sample(self,s):
        if 'pi_trim_mW' not in s:return
        ms=s['controller_ms']
        if self.pi_history and ms<self.pi_history[-1][0]:self.pi_history.clear()
        if not self.pi_history or ms!=self.pi_history[-1][0]:
            self.pi_history.append((ms,s['pi_trim_mW']/1000,s['pi_z_mW']/1000))
        self.pi_curve.setData([x[0]/1000 for x in self.pi_history],[x[1] for x in self.pi_history])
        self.integral_curve.setData([x[0]/1000 for x in self.pi_history],[x[2] for x in self.pi_history])
        self.pi_summary.setText(f"PI trim {s['pi_trim_mW']/1000:+.3f} W; integral {s['pi_z_mW']/1000:+.3f} W; "
            f"{'enabled' if s['learn_flags']&512 else 'disabled'} / {'active' if s['learn_flags']&64 else 'held'}. "
            'Recorded with each T4 measurement; PI can mask feedforward error.')
        if s.get('power_model_revision')==4:
            self.note.setText('LOCAL IDENTIFIER UNDER TEST. Referee gain/offset learning and its feedforward gates are removed. '
                'Local DAC → measured current model; charge = 1, discharge = 0. Referee PI remains and its trim is shown below. '
                'Feedforward/trim and gates describe the active converter. Test Lab is a historical controller simulation and does not validate this identifier.')

    def clear(self):
        self.pi_history.clear();self.pi_curve.setData([],[]);self.integral_curve.setData([],[])
        self.samples.clear()
        for history in self.histories: history.clear()
        for row in range(self.table.rowCount()):
            for col in (1, 2): self.table.item(row, col).setText('Not reported')
        for curve, _ in self.curves.values(): curve.setData([], [])
        self.refresh()

    def set_diagnostics(self, sample, at):
        d = sample['direction']; previous = self.samples.get(d)
        if previous and (sample['controller_ms']-previous[0]['controller_ms']) & 0xffffffff > 0x7fffffff:
            self.clear()
        self.samples[d] = (sample, at); self.histories[d].append(sample)
        for row, key in enumerate(k for k in FIELDS if k != 'direction'):
            value = sample[key]
            if key == 'status': text = STATUS[value]
            elif key == 'lock_fail': text = f'0x{value:03X}: ' + (', '.join(s for bit, s in enumerate(FAIL) if value & (1 << bit)) or 'None')
            elif value == INVALID: text = 'Unavailable'
            else: text = str(value)
            self.table.item(row, d+1).setText(text)
        for (leg, key), (curve, divisor) in self.curves.items():
            if leg == d:
                history = self.histories[d]
                curve.setData([x['controller_ms']/1000 for x in history],
                              [x[key]/divisor if x[key] != INVALID else math.nan for x in history])
        self.refresh()

    def refresh(self):
        parts = []
        for d, (sample, at) in sorted(self.samples.items()):
            age = time.monotonic()-at
            sample_age=(sample['controller_ms']-sample['sample_ms']) & 0xffffffff
            parts.append(f"{('Discharge','Charge')[d]}: {'STALE; ' if age>3 or sample_age>30 else ''}"
                f"{'locked' if sample['locked'] else 'collecting'}; sample age {sample_age} ms; {age:.1f} s since snapshot; "
                f"{sample['missed_ticks']} missed service intervals")
        self.summary.setText(' | '.join(parts) or 'Waiting for L1 diagnostics.')
        self.summary.setStyleSheet('color:#b45309;' if any(time.monotonic()-at>3 for _, at in self.samples.values()) else '')
