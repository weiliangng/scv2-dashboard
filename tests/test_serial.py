"""USB fragmentation, UI stalls, cancellation and receipt-time regressions."""
import argparse
from collections import deque
import os
from pathlib import Path
import queue
import sys
import threading
import time
import unittest
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6 import QtWidgets
from scv2_dashboard import Dashboard, FIELDS, SerialInbox, SerialReader, demo_sample


def wire_record(seq):
    sample = demo_sample(seq)
    return ('T1,' + ','.join(str(sample[f.name]) for f in FIELDS) + '\r\n').encode()


class FakeSerial:
    def __init__(self, chunks):
        self.chunks = deque(chunks)
        self.drained = threading.Event()
        self.cancelled = threading.Event()
        self.closed = False
        self.writes = []

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, size):
        if self.chunks:
            chunk = self.chunks.popleft()
            if len(chunk) > size:
                self.chunks.appendleft(chunk[size:])
            return chunk[:size]
        self.drained.set()
        self.cancelled.wait(.05)
        return b''

    def write(self, data):
        self.writes.append(data)
        return len(data)

    def flush(self):
        raise AssertionError('flush can wait indefinitely; writes must use write_timeout')

    def cancel_read(self):
        self.cancelled.set()

    def close(self):
        self.closed = True


class SerialReaderTests(unittest.TestCase):
    def test_fragmented_batched_data_keeps_reading_with_full_ui_event_queue(self):
        first, second = wire_record(1), wire_record(2)
        fake = FakeSerial([first[:17], first[17:] + second, wire_record(3)])
        events = queue.Queue(maxsize=1)
        reader = SerialReader('test', 115200, False, events)
        with patch('scv2_dashboard.serial.Serial', return_value=fake):
            reader.start()
            try:
                # The connected event fills the shared queue; it is never drained.
                self.assertTrue(fake.drained.wait(1), 'display backlog blocked serial reads')
                lines, discarded = reader.inbox.drain(time.monotonic())
                self.assertEqual(b''.join(raw for raw, _ in lines), first + second + wire_record(3))
                self.assertEqual(discarded, 0)
            finally:
                reader.stop()
                reader.join(1)
        self.assertFalse(reader.is_alive())
        self.assertTrue(fake.closed)
        self.assertEqual(events.get_nowait()[0], 'disconnected')

    def test_cli_write_never_calls_unbounded_flush(self):
        reader = SerialReader('test', 115200, True, queue.Queue())
        fake = FakeSerial([])
        reader._serial = fake
        reader._write_cli('status')
        self.assertEqual(fake.writes, [b'status\r\n'])

    def test_input_error_still_closes_port_and_reports_disconnect(self):
        reader = SerialReader('test', 115200, False, queue.Queue())
        fake = FakeSerial([])
        with patch.object(fake, 'read', side_effect=OSError('device removed')), patch(
                'scv2_dashboard.serial.Serial', return_value=fake):
            reader.start()
            reader.join(1)
        self.assertFalse(reader.is_alive())
        self.assertTrue(fake.closed)
        events = [reader.events.get_nowait()[0] for _ in range(3)]
        self.assertEqual(events, ['connected', 'error', 'disconnected'])

    def test_slow_ui_drops_complete_old_lines_and_preserves_newest(self):
        inbox = SerialInbox()
        for seq in range(100):
            inbox.append(wire_record(seq), 100 + seq * .01)
        lines, discarded = inbox.drain(100.99)
        self.assertEqual(discarded + len(lines), 100)
        self.assertGreater(discarded, 0)
        self.assertEqual(lines[-1][0], wire_record(99))
        self.assertTrue(all(timestamp >= 100.99 - .25 for _, timestamp in lines))
        self.assertTrue(all(raw.startswith(b'T1,') and raw.endswith(b'\r\n') for raw, _ in lines))
        self.assertLessEqual(sum(len(raw) for raw, _ in lines), inbox.MAX_BYTES)

    def test_stale_stopped_stream_is_never_replayed_as_live(self):
        inbox = SerialInbox()
        inbox.append(wire_record(1), 100)
        self.assertEqual(inbox.drain(101), ([], 1))

    def test_burst_memory_bound_discards_complete_lines(self):
        inbox = SerialInbox()
        for seq in range(1000):
            inbox.append(wire_record(seq), 100)
        lines, discarded = inbox.drain(100)
        self.assertEqual(discarded + len(lines), 1000)
        self.assertGreater(discarded, 0)
        self.assertLessEqual(sum(len(raw) for raw, _ in lines), inbox.MAX_BYTES)
        self.assertEqual(lines[-1][0], wire_record(999))


class SerialUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_display_uses_reader_receipt_times_and_counts_host_discards(self):
        args = argparse.Namespace(demo=False, transport='serial', baud=115200,
                                  udp_port=14551, port=None, exit_after=None, packet_timeout=3)
        window = Dashboard(args)
        window.poll_timer.stop()
        window.graph_timer.stop()
        reader = SerialReader('test', 115200, False, window.events)
        window.reader = reader
        try:
            reader.inbox.append(wire_record(1), 100)
            reader.inbox.append(wire_record(2), 100.01)
            with patch('scv2_dashboard.time.monotonic', return_value=100.2):
                window.poll_events()
            self.assertEqual(window.last_seq, 2)
            self.assertEqual(window.last_packet_time, 100.01)
            self.assertEqual(window.hud_page.received_at, 100.01)
            self.assertAlmostEqual(window.serial_ui_delay_ms, 190)
            elapsed = window.graph_history.snapshot()[0]
            self.assertAlmostEqual(elapsed[1] - elapsed[0], .01)
            self.assertIn('Host discarded: 0', window.data_rate.text())
            reader.inbox.append(wire_record(3), 100.3)
            reader.inbox.append(wire_record(4), 101)
            with patch('scv2_dashboard.time.monotonic', return_value=101.01):
                window.poll_events()
            self.assertEqual(window.last_seq, 4)
            self.assertEqual(window.frame_gaps, 1)
            self.assertEqual(window.serial_host_discards, 1)
        finally:
            window.reader = None
            window.close()


if __name__ == '__main__':
    unittest.main()
