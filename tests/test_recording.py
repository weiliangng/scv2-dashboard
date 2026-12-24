"""End-to-end passive telemetry capture tests; all transports are fake or loopback."""
import argparse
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
from session_capture import SessionRecorder, decode_session, read_session, measurement_row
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
            with patch.object(r.queue,'put_nowait',side_effect=queue.Full): r.record('serial',b'lost')
            r.stop()
            metadata,_=read_session(Path(temp)/'run')
            self.assertEqual(metadata['dropped_chunks'],1)
        class BadFile:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def write(self,*args): raise OSError('disk full')
        r=SessionRecorder(); r.queue=queue.Queue(); r.queue.put({'test':1})
        r._write(BadFile()); self.assertEqual(r.error,'disk full')
