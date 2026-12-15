"""USB-only learned-map file operations; existing firmware owns all mutations."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import time

from PySide6 import QtCore, QtWidgets
from serial.tools import list_ports

PARAMETERS = ('gain_charge', 'offset_charge_A', 'gain_discharge', 'offset_discharge_A')
COEFFICIENTS = ('A_INP', 'B_INP', 'A_INN', 'B_INN')
FORMAT = 'scv2-board-map-v1'


def validate_map(values):
    if not isinstance(values, dict) or set(values) != set(PARAMETERS):
        raise ValueError('Expected exactly two gains and two offsets.')
    for index, name in enumerate(PARAMETERS):
        value = values[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f'{name} must be a finite number.')
        if not ((.8 <= value <= 1.2) if index % 2 == 0 else (-1.5 <= value <= 1.5)):
            raise ValueError(f'{name} is outside firmware bounds.')
    return {name: float(values[name]) for name in PARAMETERS}


def parse_status(text):
    if 'err:' in text.lower():
        raise ValueError(text.strip())
    local=re.search(r'Local-only mode/feedback/flags/checkpoint: (\d+)/(\d+)/0x([\da-fA-F]+)/(\d+)',text)
    if local:
        mask=re.search(r'Local lock mask: (\d+)',text)
        if not mask:raise ValueError('Incomplete local-only status')
        return dict(local_only=True,flags=int(local[3],16),generation=int(local[4]),lock_mask=int(mask[1]),version=0,counts=(0,0,0,0))
    header = re.search(r'checkpoint: (\d+)/(\d+)/0x([\da-fA-F]+)/(\d+)/(\d+)', text)
    counts = re.search(r'Windows charge/discharge/accepted/rejected: (\d+)/(\d+)/(\d+)/(\d+)', text)
    if not header or not counts:
        raise ValueError('Incomplete learn status response; no calibration was applied.')
    values = {}
    for name in PARAMETERS + COEFFICIENTS:
        match = re.search(r'(?:^|[\r\n])' + re.escape(name) + r'=([^\s]+)', text)
        if not match:
            raise ValueError(f'Board did not report {name}.')
        values[name] = float(match[1])
        if not math.isfinite(values[name]):
            raise ValueError(f'Board reported invalid {name}.')
    return {'map': validate_map({name: values[name] for name in PARAMETERS}),
            'coefficients': {name: values[name] for name in COEFFICIENTS},
            'flags': int(header[3], 16), 'version': int(header[4]),
            'generation': int(header[5]), 'counts': tuple(map(int, counts.groups()))}


def seed_for(status):
    m, c = status['map'], status['coefficients']
    if status.get('flags',0)&1024: return [c[name] for name in COEFFICIENTS]
    return [c['A_INP'] + c['B_INP'] * m['offset_charge_A'],
            c['B_INP'] * m['gain_charge'],
            c['A_INN'] + c['B_INN'] * m['offset_discharge_A'],
            c['B_INN'] * m['gain_discharge']]


def document(status, board_serial):
    if status.get('local_only'):raise ValueError('Referee maps removed; use the local-model board checkpoint.')
    return {'format': FORMAT, 'created_utc': datetime.now(timezone.utc).isoformat(),
            'board_usb_serial': board_serial, 'map': status['map'],
            'power_model_revision': 3 if status.get('flags',0)&1024 else 2,
            'base_dac_seed': seed_for(status),
            'contents': ('Referee power correction only; local knees/weights stay on the board. Loading starts fresh referee history.' if status.get('flags',0)&1024 else 'Learned map only. Loading starts fresh learning history.'),
            'source_checkpoint': status['generation'], 'source_counts': list(status['counts'])}


def validate_document(data, board_serial, status=None):
    if not isinstance(data, dict) or data.get('format') != FORMAT:
        raise ValueError('This is not an SCV2 board calibration map file.')
    if not board_serial or data.get('board_usb_serial') != board_serial:
        raise ValueError('This calibration file belongs to a different USB board.')
    if status is not None and data.get('power_model_revision',2)!=(3 if status.get('flags',0)&1024 else 2):
        raise ValueError('Calibration model differs: nominal DAC and measured capacitor power corrections cannot be interchanged.')
    values = validate_map(data.get('map'))
    seed = data.get('base_dac_seed')
    if not isinstance(seed, list) or len(seed) != 4 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in seed):
        raise ValueError('The file has no valid base calibration identity.')
    if status is not None and any(abs(a-b) > (.02 if i % 2 == 0 else .002)
                                  for i, (a, b) in enumerate(zip(seed, seed_for(status)))):
        raise ValueError('The board base calibration has changed since this map was saved.')
    return values


def write_document(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name+'.', suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, indent=2, allow_nan=False)
            stream.write('\n')
        temp.replace(path)
    finally:
        if temp is not None and temp.exists():
            temp.unlink()


def backup_directory():
    root = (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False)
            else Path(__file__).resolve().parents[1])
    return root/'calibrations'


class BoardCalibrationController(QtCore.QObject):
    """One response-driven USB transaction, with durable-save verification."""
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.pending = None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._poll)

    @property
    def busy(self):
        return self.pending is not None

    def _serial(self):
        port = self.owner.reader.port
        serial = next((p.serial_number for p in list_ports.comports() if p.device == port), None)
        if not serial:
            raise ValueError('Cannot identify this USB board. Reconnect its USB COM port.')
        return serial

    def _guard(self, changing=False):
        if not self.owner.usb_calibration_available():
            raise ValueError('Calibration actions require the connected USB COM port with USB telemetry enabled.')
        page = self.owner.adaptive
        if not page.sample_fresh():
            raise ValueError('Wait for fresh T2 telemetry from the USB board.')
        if changing and (not page.sample.get('uvlo') or page.sample.get('swen_out')):
            raise ValueError('Turn the DC bus off: reset/load require UVLO active and SWEN off.')

    def start(self, kind, path=None):
        if self.busy or self.owner.cli_busy:
            return
        try:
            self._guard(kind in ('reset', 'load'))
            if self.owner.adaptive.sample.get('power_model_revision')==4 and kind in ('load','export'):
                raise ValueError('Referee map import/export is unavailable on local-only firmware.')
            board_serial = self._serial()
            data = None
            if kind == 'export':
                if path is None:
                    path, _ = QtWidgets.QFileDialog.getSaveFileName(
                        self.owner, 'Save calibration map locally', f'SCV2-{board_serial}.json', 'JSON (*.json)')
                if not path:
                    return
            elif kind == 'load':
                if path is None:
                    path, _ = QtWidgets.QFileDialog.getOpenFileName(
                        self.owner, 'Load calibration map from file', '', 'JSON (*.json)')
                if not path:
                    return
                if Path(path).stat().st_size > 65536:
                    raise ValueError('Calibration file is too large.')
                data = json.loads(Path(path).read_text(encoding='utf-8'))
                validate_document(data, board_serial)
            elif kind not in ('reset', 'checkpoint'):
                raise ValueError('Unknown calibration action.')
            # A native Windows file picker can suspend Qt timers. Drain fresh
            # USB input after it closes before checking freshness again.
            self.owner.poll_events()
            self._guard(kind in ('reset', 'load'))
            self.pending = {'kind': kind, 'path': path, 'document': data, 'serial': board_serial,
                            'reader': self.owner.reader, 'stage': 'snapshot',
                            'deadline': time.monotonic()+20, 'ram_changed': False}
            self.owner.adaptive.set_operation('Reading calibration from USB board...', True)
            self._send('learn status')
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self._fail(str(exc))

    def _send(self, command):
        p = self.pending
        self._guard(p['kind'] in ('reset', 'load'))
        if self.owner.reader is not p['reader'] or self._serial() != p['serial']:
            raise ValueError('The USB board connection changed during this operation.')
        p['command'] = command
        self.owner.cli_busy = True
        self.owner.reader.submit_command(command)
        self.owner.update_transport_controls()

    def handle_result(self, command, response, error):
        p = self.pending
        if p is None or command != p.get('command'):
            return False
        try:
            if error or 'err:' in response.lower():
                raise ValueError(error or response.strip())
            if p['stage'] == 'snapshot':
                status = parse_status(response)
                if status['flags'] & 16:
                    raise ValueError('A calibration change is already pending. Wait and retry.')
                if status.get('local_only') and p['kind']=='reset':
                    p.update(stage='local_reset_ack',local_only=True)
                    self._send('learn reset')
                elif p['kind'] == 'export':
                    write_document(p['path'], document(status, p['serial']))
                    self._finish(f'Saved calibration map to {p["path"]}. Learning history is not included.')
                elif p['kind'] == 'checkpoint':
                    p.update(stage='save_ack', baseline=status['generation'])
                    self._send('learn save')
                else:
                    values = (dict(zip(PARAMETERS, (1., 0., 1., 0.))) if p['kind'] == 'reset' else
                              validate_document(p['document'], p['serial'], status))
                    serial_name = re.sub(r'[^A-Za-z0-9_-]', '_', p['serial'])[:64]
                    backup = backup_directory()/('before-'+p['kind']+'-'+serial_name+'-'+
                                                datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.json')
                    write_document(backup, document(status, p['serial']))
                    p.update(stage='set_ack', values=values, old_version=status['version'], backup=str(backup))
                    self._send('learn set '+' '.join(f'{values[name]:.9g}' for name in PARAMETERS))
            elif p['stage']=='local_reset_ack':
                if 'ok:' not in response:raise ValueError('Board did not acknowledge local reset')
                p.update(stage='local_reset_wait',ram_changed=True)
                self._send('learn status')
            elif p['stage']=='local_reset_wait':
                status=parse_status(response)
                if not status.get('local_only'):raise ValueError('Firmware changed during reset')
                if status['flags']&16 or status['lock_mask']:self._wait()
                else:
                    p.update(stage='save_ack',baseline=status['generation'])
                    self._send('learn save')
            elif p['stage'] == 'set_ack':
                if 'ok:' not in response:
                    raise ValueError('Board did not acknowledge the calibration change.')
                p.update(stage='verify_ram', ram_changed=True)
                self._send('learn status')
            elif p['stage'] == 'verify_ram':
                status = parse_status(response)
                if self._map_matches(status) and status['version'] != p['old_version'] and not any(status['counts']):
                    p.update(stage='save_ack', baseline=status['generation'])
                    self._send('learn save')
                else:
                    self._wait()
            elif p['stage'] == 'save_ack':
                if 'queued:' not in response:
                    raise ValueError('Board did not acknowledge the checkpoint request.')
                p['stage'] = 'verify_flash'
                self.owner.adaptive.set_operation('Waiting for board save: |load| < 10 W for 3 s, SWEN off...', True)
                self._wait()
            elif p['stage'] == 'verify_flash':
                status = parse_status(response)
                if status['flags'] & 32:
                    raise ValueError('The board reported a flash save failure.')
                if p['kind'] in ('reset', 'load') and ((status.get('local_only') and (status['flags']&16 or status['lock_mask'])) or (not status.get('local_only') and (not self._map_matches(status) or any(status['counts'])))):
                    raise ValueError('The calibration changed before its save could be verified.')
                if status['generation'] != p['baseline'] and not status['flags'] & (2 | 8 | 32):
                    if p['kind'] == 'reset' and not p.get('second_reset_copy'):
                        # Replace both alternating logical slots. Otherwise a
                        # later fallback could resurrect the pre-reset fit.
                        p.update(second_reset_copy=True, baseline=status['generation'], stage='save_ack')
                        self.owner.adaptive.set_operation('Reset saved; replacing the previous checkpoint copy...', True)
                        self._send('learn save')
                        return True
                    label = {'reset': 'Reset map and cleared learning history',
                             'load': 'Loaded map with fresh learning history',
                             'checkpoint': 'Saved learned checkpoint'}[p['kind']]
                    self._finish(f'{label}; board checkpoint {status["generation"]} verified.'+
                                 (f' Previous map backup: {p["backup"]}' if p.get('backup') else ''))
                else:
                    self._wait()
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self._fail(str(exc))
        return True

    def _map_matches(self, status):
        return all(abs(status['map'][key]-value) <= 2e-6 for key, value in self.pending['values'].items())

    def _wait(self):
        if time.monotonic() >= self.pending['deadline']:
            raise ValueError('Timed out waiting for the board checkpoint; save completion is unconfirmed.')
        self.timer.start(250)

    def _poll(self):
        if not self.busy:
            return
        try:
            if time.monotonic() >= self.pending['deadline']:
                raise ValueError('Timed out waiting for the board checkpoint; save completion is unconfirmed.')
            self._send('learn status')
        except (ValueError, OSError) as exc:
            self._fail(str(exc))

    def disconnected(self):
        if self.busy:
            self._fail('USB disconnected before calibration completion was verified.')

    def _fail(self, text):
        if self.pending and self.pending.get('ram_changed'):
            text += ' The RAM map may have changed; check the board checkpoint before rebooting.'
        self._finish('Failed: '+text, error=True)

    def _finish(self, text, error=False):
        self.timer.stop()
        self.pending = None
        self.owner.adaptive.set_operation(text, False, error)
        self.owner.update_transport_controls()
