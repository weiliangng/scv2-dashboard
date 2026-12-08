import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from board_calibration import (PARAMETERS, document, parse_status, validate_document,
                               validate_map, write_document)
from scv2_dashboard import Dashboard, SerialReader, T2_FIELDS, demo_sample

OLD = dict(zip(PARAMETERS, (1.02, .25, .97, -.4)))
IDENTITY = dict(zip(PARAMETERS, (1., 0., 1., 0.)))


def response(values=OLD, generation=6, version=5, flags=4, counts=(10, 12, 22, 1), seed_shift=0):
    seed = (2754.776856+seed_shift, -124.090912, 2754.776856, 124.090912)
    coefficients = {}
    for i, suffix in ((0, 'INP'), (2, 'INN')):
        slope = seed[i+1]/values[PARAMETERS[i]]
        coefficients['A_'+suffix] = seed[i]-slope*values[PARAMETERS[i+1]]
        coefficients['B_'+suffix] = slope
    return ('Adaptive mode/feedback/flags/map-version/checkpoint: '
            f'2/0/0x{flags:02X}/{version}/{generation}\r\n' +
            ''.join(f'{key}={value:.6f}\r\n' for key, value in (values | coefficients).items()) +
            'Windows charge/discharge/accepted/rejected: '+ '/'.join(map(str, counts))+'\r\nscv2> ')


class MapFileTests(unittest.TestCase):
    def test_file_round_trip_preserves_map_and_seed_not_evidence(self):
        status = parse_status(response())
        saved = document(status, 'BOARD-A')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'map.json'
            write_document(path, saved)
            loaded = json.loads(path.read_text())
        self.assertEqual(validate_document(loaded, 'BOARD-A', status), OLD)
        self.assertNotIn('information_matrix', loaded)
        self.assertIn('fresh learning history', loaded['contents'])

    def test_corrupt_wrong_board_and_changed_base_are_rejected(self):
        saved = document(parse_status(response()), 'BOARD-A')
        for bad in ({}, saved | {'format': 'wrong'}, saved | {'board_usb_serial': 'BOARD-B'},
                    saved | {'base_dac_seed': []}, saved | {'map': OLD | {'gain_charge': float('nan')}},
                    saved | {'map': OLD | {'gain_charge': True}},
                    saved | {'map': OLD | {'offset_charge_A': 1.50001}}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError): validate_document(bad, 'BOARD-A')
        with self.assertRaisesRegex(ValueError, 'base calibration'):
            validate_document(saved, 'BOARD-A', parse_status(response(seed_shift=5)))

    def test_truncated_cli_and_error_cannot_be_exported_as_valid_map(self):
        for text in ('ok\r\nscv2> ', 'err: USB unavailable', response().replace('B_INN=', 'missing=')):
            with self.assertRaises(ValueError): parse_status(text)

    def test_firmware_bounds_enforced(self):
        for name, value in (('gain_charge', .79), ('gain_discharge', 1.21),
                            ('offset_charge_A', -1.51), ('offset_discharge_A', float('inf'))):
            with self.subTest(name=name):
                with self.assertRaises(ValueError): validate_map(OLD | {name: value})


class CalibrationWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        args = argparse.Namespace(demo=False, exit_after=None, transport='serial', baud=115200,
                                  port=None, udp_port=14551, tcp_host='127.0.0.1', tcp_port=8881,
                                  packet_timeout=3)
        self.window = Dashboard(args)
        self.window.poll_timer.stop()
        self.window.graph_timer.stop()
        self.reader = SerialReader('COM-TEST', 115200, True, self.window.events)
        self.window.reader = self.reader
        self.window.serial_connected = True
        self.window.auto_telemetry.setChecked(True)
        self.control = self.window.board_calibration
        self.folder = tempfile.TemporaryDirectory()
        self.port_patch = patch('board_calibration.list_ports.comports', return_value=[
            SimpleNamespace(device='COM-TEST', serial_number='BOARD-A')])
        self.backup_patch = patch('board_calibration.backup_directory', return_value=Path(self.folder.name)/'backups')
        self.port_patch.start(); self.backup_patch.start()
        self.set_sample()

    def tearDown(self):
        self.control.timer.stop()
        self.window.reader = None  # The test's transport has no running thread.
        self.window.close(); self.app.processEvents()
        self.port_patch.stop(); self.backup_patch.stop(); self.folder.cleanup()

    def set_sample(self, **changes):
        sample = {field.name: 0 for field in T2_FIELDS}
        sample.update(demo_sample(1))
        sample.update(algo=2, uvlo=1, swen_out=0, controller_ms=10000)
        sample.update(changes)
        self.window.consume_sample(sample)
        self.window.update_transport_controls()

    def take(self, expected):
        self.assertEqual(self.reader.commands.get_nowait(), expected)
        self.command = expected

    def result(self, text, error=None):
        self.window.events.put(('command_result', self.command, text, error))
        self.window.poll_events()

    def poll(self):
        self.control.timer.stop(); self.control._poll(); self.take('learn status')

    def apply_reset(self):
        self.control.start('reset'); self.take('learn status'); self.result(response())
        self.take('learn set 1 0 1 0'); self.result('ok: RAM map staged; learn save requests persistence\r\nscv2> ')
        self.take('learn status')
        self.result(response(IDENTITY, version=6, flags=6, counts=(0, 0, 0, 0)))
        self.take('learn save')
        self.result('queued: checkpoint waits for quiet SWEN-off window\r\nscv2> ')

    def test_reset_backs_up_clears_and_waits_for_flash_completion(self):
        self.apply_reset()
        self.assertTrue(self.control.busy)
        self.assertFalse(self.window.adaptive.calibration_menu.isEnabled())
        self.poll(); self.result(response(IDENTITY, version=6, flags=14, counts=(0, 0, 0, 0)))
        self.assertTrue(self.control.busy)  # queued is not durable success
        self.poll(); self.result(response(IDENTITY, generation=7, version=6, counts=(0, 0, 0, 0)))
        self.assertTrue(self.control.busy)  # alternate old checkpoint still needs replacing
        self.take('learn save'); self.result('queued: waits\r\nscv2> ')
        self.poll(); self.result(response(IDENTITY, generation=8, version=6, counts=(0, 0, 0, 0)))
        self.assertFalse(self.control.busy)
        self.assertIn('checkpoint 8 verified', self.window.adaptive.operation.text())
        backups = list((Path(self.folder.name)/'backups').glob('*.json'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text())['map'], OLD)

    def test_load_map_uses_existing_set_command_then_persists(self):
        path = Path(self.folder.name)/'map.json'
        write_document(path, document(parse_status(response()), 'BOARD-A'))
        self.control.start('load', path); self.take('learn status'); self.result(response())
        self.take('learn set 1.02 0.25 0.97 -0.4')
        self.result('ok: RAM map staged\r\nscv2> ')
        self.take('learn status'); self.result(response(version=6, flags=6, counts=(0, 0, 0, 0)))
        self.take('learn save'); self.result('queued: waits\r\nscv2> ')
        self.poll(); self.result(response(generation=7, version=6, counts=(0, 0, 0, 0)))
        self.assertIn('Loaded map with fresh learning history', self.window.adaptive.operation.text())

    def test_save_local_reads_board_and_never_writes_flash(self):
        path = Path(self.folder.name)/'export.json'
        self.control.start('export', path); self.take('learn status'); self.result(response())
        self.assertEqual(json.loads(path.read_text())['map'], OLD)
        self.assertTrue(self.reader.commands.empty())
        self.assertFalse(self.control.busy)

    def test_unsafe_stale_and_network_connections_never_mutate(self):
        self.set_sample(uvlo=0)
        self.assertFalse(self.window.adaptive.reset.isEnabled())
        self.assertTrue(self.window.adaptive.save_local.isEnabled())
        self.control.start('reset'); self.assertTrue(self.reader.commands.empty())
        self.set_sample(); self.window.adaptive.sample_at = time.monotonic()-3
        self.control.start('reset'); self.assertTrue(self.reader.commands.empty())
        self.set_sample(); self.window.serial_connected = False
        self.control.start('reset'); self.assertTrue(self.reader.commands.empty())
        self.assertFalse(self.control.busy)

    def test_disconnection_or_rejection_never_reports_durable_success(self):
        self.control.start('reset'); self.take('learn status'); self.result(response())
        self.take('learn set 1 0 1 0'); self.result('err: missing UVLO/SWEN-off guard\r\nscv2> ')
        self.assertFalse(self.control.busy)
        self.assertNotIn('verified', self.window.adaptive.operation.text())
        self.apply_reset(); self.control.disconnected()
        self.assertFalse(self.control.busy)
        self.assertIn('RAM map may have changed', self.window.adaptive.operation.text())

    def test_file_identity_mismatch_sends_no_set_command(self):
        path = Path(self.folder.name)/'map.json'
        write_document(path, document(parse_status(response()), 'BOARD-B'))
        self.control.start('load', path)
        self.assertTrue(self.reader.commands.empty())
        write_document(path, document(parse_status(response(seed_shift=5)), 'BOARD-A'))
        self.control.start('load', path); self.take('learn status'); self.result(response())
        self.assertTrue(self.reader.commands.empty())
        self.assertIn('base calibration', self.window.adaptive.operation.text())

    def test_timeout_does_not_claim_saved(self):
        self.apply_reset(); self.control.pending['deadline'] = time.monotonic()-1
        self.control.timer.stop(); self.control._poll()
        self.assertFalse(self.control.busy)
        self.assertIn('unconfirmed', self.window.adaptive.operation.text())
        self.assertNotIn('checkpoint 7 verified', self.window.adaptive.operation.text())

    def test_backup_failure_prevents_reset_command(self):
        self.control.start('reset'); self.take('learn status')
        with patch('board_calibration.write_document', side_effect=OSError('disk full')):
            self.result(response())
        self.assertTrue(self.reader.commands.empty())
        self.assertIn('disk full', self.window.adaptive.operation.text())

    def test_changed_usb_identity_prevents_reset_command(self):
        self.control.start('reset'); self.take('learn status')
        with patch('board_calibration.list_ports.comports', return_value=[
                SimpleNamespace(device='COM-TEST', serial_number='BOARD-B')]):
            self.result(response())
        self.assertTrue(self.reader.commands.empty())
        self.assertIn('connection changed', self.window.adaptive.operation.text())


if __name__ == '__main__':
    unittest.main()
