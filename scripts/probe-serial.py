"""Compare serial receive strategies without UI rendering.

Disconnect the dashboard first. Sends only telemetry on/off to the USB CLI.
Do not use with a receive-only UART adapter.
"""
import argparse
import json
import sys
import time
from pathlib import Path
import serial
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from scv2_dashboard import NewlineStreamParser, parse_t1


def measure(port, mode, seconds):
    parser = NewlineStreamParser()
    records, arrivals, backlogs = [], [], []
    malformed = reads = total_bytes = 0
    with serial.Serial(port, 115200, timeout=.05, write_timeout=.5) as connection:
        try:
            connection.write(b'telemetry on\r\n')
            started = time.monotonic()
            cpu_started = time.process_time()
            while time.monotonic() - started < seconds:
                waiting = connection.in_waiting
                backlogs.append(waiting)
                chunk = (connection.readline() if mode == 'readline' else
                         connection.read(min(waiting, 16384) or 1))
                reads += 1
                total_bytes += len(chunk)
                now = time.monotonic()
                for raw in parser.feed(chunk):
                    text = raw.decode('utf-8', errors='replace')
                    sample = parse_t1(text)
                    if sample:
                        records.append(sample)
                        arrivals.append(now)
                    elif text.startswith(('T1,','T2,')):
                        malformed += 1
            elapsed = time.monotonic() - started
            cpu = time.process_time() - cpu_started
        finally:
            connection.write(b'telemetry off\r\n')
    gaps = 0
    for previous, current in zip(records, records[1:]):
        delta = (current['seq'] - previous['seq']) & 0xffffffff
        if 1 < delta < 0x80000000:
            gaps += delta - 1
    intervals = sorted((b-a)*1000 for a,b in zip(arrivals,arrivals[1:]))
    return dict(mode=mode, seconds=round(elapsed,3), records=len(records),
                hz=round(len(records)/elapsed,2), sequence_gaps=gaps,
                firmware_drop_first=records[0]['usb_drop'] if records else None,
                firmware_drop_last=records[-1]['usb_drop'] if records else None,
                malformed=malformed, max_driver_backlog_bytes=max(backlogs,default=0),
                p95_driver_backlog_bytes=sorted(backlogs)[int(.95*(len(backlogs)-1))],
                cpu_seconds=round(cpu,3), python_read_calls=reads, bytes=total_bytes,
                max_record_delivery_gap_ms=round(max(intervals,default=0),3),
                p95_record_delivery_gap_ms=round(intervals[int(.95*(len(intervals)-1))],3) if intervals else None)

if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--port',required=True)
    ap.add_argument('--seconds',type=float,default=8)
    ap.add_argument('--output',type=Path,help='Optional JSON results path')
    args=ap.parse_args()
    if args.seconds <= 0:
        ap.error('--seconds must be positive')
    results=[]
    for mode in ('readline','chunk','readline','chunk'):
        result=measure(args.port,mode,args.seconds)
        results.append(result)
        print(json.dumps(result),flush=True)
    if args.output:
        args.output.write_text(json.dumps(results,indent=2))
