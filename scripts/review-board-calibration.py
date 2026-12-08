"""Offscreen review of real calibration menu actions against a fake USB board."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from PySide6 import QtCore, QtGui, QtWidgets
from board_calibration import PARAMETERS
from scv2_dashboard import Dashboard, SerialReader, T2_FIELDS, demo_sample


def main():
    out = ROOT/'.build/board-calibration-review'
    out.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = Dashboard(argparse.Namespace(demo=False, exit_after=None, transport='serial', baud=115200,
        port=None, udp_port=14551, tcp_host='127.0.0.1', tcp_port=8881, packet_timeout=3))
    window.resize(1280, 900)
    window.tabs.setCurrentWidget(window.setup);window.setup.stages.setCurrentRow(4)
    window.show(); app.processEvents()
    reader = SerialReader('REVIEW-USB', 115200, True, window.events)
    board = {'map': dict(zip(PARAMETERS, (1., -.611198, .967696, -.997097))),
             'generation': 6, 'version': 322, 'counts': (222, 110, 321, 24), 'flags': 4}
    commands = []

    def status():
        m = board['map']
        coefficients = {}
        for i, suffix in ((0, 'INP'), (2, 'INN')):
            b = (-124.090912 if i == 0 else 124.090912)/m[PARAMETERS[i]]
            coefficients['A_'+suffix] = 2754.776856-b*m[PARAMETERS[i+1]]
            coefficients['B_'+suffix] = b
        return (f'Adaptive mode/feedback/flags/map-version/checkpoint: 2/0/0x{board["flags"]:02X}/'
                f'{board["version"]}/{board["generation"]}\r\n'+
                ''.join(f'{k}={v:.6f}\r\n' for k, v in (m | coefficients).items())+
                'Windows charge/discharge/accepted/rejected: '+ '/'.join(map(str, board['counts']))+'\r\nscv2> ')

    def sample():
        s = {field.name: 0 for field in T2_FIELDS}
        s.update(demo_sample(1)); s.update(algo=2, feedback=0, uvlo=1, swen_out=0, vb_mV=150,
            controller_ms=int(time.monotonic()*1000) & 0xffffffff,
            checkpoint_gen=board['generation'], map_ver=board['version'], learn_flags=board['flags'],
            gain_p_ppm=round(board['map']['gain_charge']*1e6), offset_p_uA=round(board['map']['offset_charge_A']*1e6),
            gain_n_ppm=round(board['map']['gain_discharge']*1e6), offset_n_uA=round(board['map']['offset_discharge_A']*1e6),
            windows_p=board['counts'][0], windows_n=board['counts'][1], learn_accept=board['counts'][2], learn_reject=board['counts'][3])
        return s

    def submit(command):
        commands.append(command)
        if command == 'learn status':
            result = status()
        elif command.startswith('learn set '):
            board.update(map=dict(zip(PARAMETERS, map(float, command.split()[2:]))),
                         version=board['version']+1, counts=(0, 0, 0, 0), flags=6)
            result = 'ok: RAM map staged; learn save requests persistence\r\nscv2> '
        elif command == 'learn save':
            board.update(generation=board['generation']+1, flags=4)
            result = 'queued: checkpoint waits for |load| < 10 W for 3 s and a SWEN-off window\r\nscv2> '
        else:
            raise AssertionError(command)
        window.events.put(('command_result', command, result, None))
        window.events.put(('sample', sample()))

    def finish():
        deadline = time.monotonic()+4
        while window.board_calibration.busy and time.monotonic() < deadline:
            app.processEvents(); time.sleep(.01)
        assert not window.board_calibration.busy, window.adaptive.operation.text()
        assert not window.adaptive.operation.text().startswith('Failed:'), window.adaptive.operation.text()
        app.processEvents()

    try:
        window.consume_sample(sample())
        assert not window.adaptive.calibration_menu.isEnabled()
        window.grab().save(str(out/'01-disconnected.png'))
        window.reader = reader; window.serial_connected = True
        window.auto_telemetry.setChecked(True); window.update_transport_controls()
        with ExitStack() as stack:
            stack.enter_context(patch('board_calibration.list_ports.comports', return_value=[
                SimpleNamespace(device='REVIEW-USB', serial_number='REVIEW-BOARD')]))
            stack.enter_context(patch('board_calibration.backup_directory', return_value=out/'backups'))
            stack.enter_context(patch.object(reader, 'submit_command', side_effect=submit))
            stack.enter_context(patch('board_calibration.QtWidgets.QFileDialog.getSaveFileName',
                                     return_value=(str(out/'saved-map.json'), 'JSON')))
            stack.enter_context(patch('board_calibration.QtWidgets.QFileDialog.getOpenFileName',
                                     return_value=(str(out/'saved-map.json'), 'JSON')))
            page = window.adaptive
            assert page.reset.isEnabled() and page.load_local.isEnabled()
            page.calibration_menu.menu().popup(page.calibration_menu.mapToGlobal(
                QtCore.QPoint(0, page.calibration_menu.height())))
            app.processEvents()
            # Include the actual popup in the review capture.
            canvas = window.grab()
            painter = QtGui.QPainter(canvas)
            pos = page.calibration_menu.menu().mapToGlobal(QtCore.QPoint(0, 0))-window.mapToGlobal(QtCore.QPoint(0, 0))
            painter.drawPixmap(pos, page.calibration_menu.menu().grab()); painter.end()
            canvas.save(str(out/'02-calibration-menu.png'))
            page.calibration_menu.menu().hide()
            page.save_local.trigger(); finish()
            assert (out/'saved-map.json').exists()
            page.reset.trigger(); finish()
            assert board['map'] == dict(zip(PARAMETERS, (1., 0., 1., 0.)))
            assert board['counts'] == (0, 0, 0, 0)
            window.grab().save(str(out/'03-reset-verified.png'))
            page.load_local.trigger(); finish()
            assert board['map']['offset_charge_A'] == -.611198
            assert board['counts'] == (0, 0, 0, 0)
            window.grab().save(str(out/'04-loaded-verified.png'))
            assert window.width() == 1280
            (out/'verification.json').write_text(json.dumps({'passed': True,
                'real_menu_actions': True, 'hardware_access': False, 'window_width': window.width(),
                'commands': commands, 'final_state': board}, indent=2), encoding='utf-8')
            print('Calibration menu export/reset/load, zeroed history, durable-save workflow and 1280px rendering: PASS')
    finally:
        window.reader = None; window.close(); app.processEvents()


if __name__ == '__main__':
    main()
