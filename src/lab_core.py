"""Session capture and passive measurement projection. No controller or learner state."""
from __future__ import annotations

import base64
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import threading
import time

import math
import csv

from scv2_sim.settings import telemetry_extension_fields

# Schema is immutable for the process. Avoid a JSON file read for every sample.
T2_EXTENSION_FIELDS = tuple(telemetry_extension_fields())


class SessionRecorder:
    """Bounded asynchronous ingress recorder, upstream of UI dropping/coalescing."""
    def __init__(self):
        self.lock = threading.Lock()
        self.active = False
        self.error = None
        self.dropped = 0
        self.written = 0
        self.writer_stop=threading.Event()

    def start(self, directory, metadata):
        self.stop()
        if hasattr(self,'thread') and self.thread.is_alive():
            raise OSError('Previous session writer has not finished; check storage before starting another recording')
        directory=Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        self.path=directory
        from scv2_sim.settings import provenance as engine_provenance
        provenance=engine_provenance()
        self.metadata={'engine':provenance,'format':'scv2-session-v1','started_utc':datetime.now(timezone.utc).isoformat(),
                       'metadata':metadata,'complete':False,
                       'board_firmware_identity':'Not reported by T1/T2; engine manifest describes local simulator/source only'}
        (directory/'session.json').write_text(json.dumps(self.metadata,indent=2),encoding='utf-8')
        file=(directory/'ingress.jsonl').open('w',encoding='utf-8')
        with self.lock:
            self.origin=time.monotonic()
            self.queue=queue.Queue(maxsize=4096)
            self.writer_stop.clear()
            self.active=True; self.error=None; self.dropped=0; self.written=0
        self.thread=threading.Thread(target=self._write,args=(file,),daemon=True)
        self.thread.start()

    def record(self, source, raw=b'', received_at=None, event=None):
        with self.lock:
            if not self.active: return
            item={'time_s':(time.monotonic() if received_at is None else received_at)-self.origin,
                  'source':source,'raw_b64':base64.b64encode(raw).decode('ascii')}
            if event is not None: item['event']=event
            try: self.queue.put_nowait(item)
            except queue.Full: self.dropped+=1

    def _write(self,file):
        try:
            with file:
                while True:
                    try: item=self.queue.get(timeout=.1)
                    except queue.Empty:
                        if self.writer_stop.is_set(): break
                        continue
                    if item is None: break
                    if '_barrier' in item:
                        file.flush()
                        item['bytes'] = file.buffer.tell()
                        item['written'] = self.written
                        item['dropped'] = self.dropped
                        item['_barrier'].set()
                        continue
                    file.write(json.dumps(item,separators=(',',':'))+'\n')
                    file.flush()  # preserve the completed prefix after an interrupted run
                    self.written+=1
        except (OSError,ValueError) as exc:
            self.error=str(exc)

    def snapshot(self, directory):
        """Copy a flushed complete ingress prefix without stopping capture."""
        if not hasattr(self, 'path'):
            raise ValueError('No telemetry capture available')
        directory = Path(directory)
        if self.active:
            barrier = {'_barrier': threading.Event()}
            try:
                with self.lock:
                    self.queue.put(barrier, timeout=3)
            except queue.Full as exc:
                raise OSError('Telemetry writer queue is full; capture remains active') from exc
            if not barrier['_barrier'].wait(3):
                raise OSError('Telemetry writer did not flush; capture remains active')
            size, written, dropped = barrier['bytes'], barrier['written'], barrier['dropped']
        else:
            if hasattr(self, 'thread') and self.thread.is_alive():
                raise OSError('Telemetry writer is still finishing')
            size = (self.path/'ingress.jsonl').stat().st_size
            written, dropped = self.written, self.dropped
        directory.mkdir(parents=True, exist_ok=False)
        with (self.path/'ingress.jsonl').open('rb') as src, (directory/'ingress.jsonl').open('wb') as dst:
            remaining = size
            while remaining:
                chunk = src.read(min(1024*1024, remaining))
                if not chunk:
                    raise OSError('Telemetry capture ended before its flushed boundary')
                dst.write(chunk)
                remaining -= len(chunk)
        metadata = {**self.metadata, 'complete': self.error is None, 'snapshot': True,
                    'source_session': str(self.path), 'ingress_chunks': written,
                    'dropped_chunks': dropped, 'error': self.error}
        (directory/'session.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
        return directory

    def stop(self):
        with self.lock:
            if not self.active: return
            self.active=False
        self.writer_stop.set()
        self.thread.join(timeout=3)
        self.metadata.update(complete=not self.thread.is_alive() and self.error is None,
                             ingress_chunks=self.written,dropped_chunks=self.dropped,error=self.error)
        try: (self.path/'session.json').write_text(json.dumps(self.metadata,indent=2),encoding='utf-8')
        except OSError as exc: self.error=str(exc)


def read_session(directory):
    directory=Path(directory)
    metadata=json.loads((directory/'session.json').read_text(encoding='utf-8'))
    if metadata.get('format')!='scv2-session-v1': raise ValueError('Unsupported session format')
    return metadata, list(iter_session_records(directory))


def iter_session_records(directory):
    directory = Path(directory)
    with (directory/'ingress.jsonl').open(encoding='utf-8') as file:
        for number,line in enumerate(file,1):
            try:
                item=json.loads(line)
                item['raw']=base64.b64decode(item['raw_b64'],validate=True)
                if not math.isfinite(item['time_s']): raise ValueError('Invalid timestamp')
                yield item
            except (ValueError,KeyError) as exc:
                raise ValueError(f'Corrupt ingress record {number}: {exc}') from exc


def decode_session(directory, parse_t1, parser_factory, wireless_record, timeline_factory):
    metadata=json.loads((Path(directory)/'session.json').read_text(encoding='utf-8'))
    stats = {}
    decoded=list(iter_decoded_session(directory, parse_t1, parser_factory, wireless_record, timeline_factory, stats))
    return metadata,decoded,stats.get('errors',0)


def iter_decoded_session(directory, parse_t1, parser_factory, wireless_record, timeline_factory, stats=None):
    metadata=json.loads((Path(directory)/'session.json').read_text(encoding='utf-8'))
    if metadata.get('format')!='scv2-session-v1': raise ValueError('Unsupported session format')
    records=iter_session_records(directory)
    parser=parser_factory(); timeline=timeline_factory()
    epoch=0; last_time=None; last_seq=None; previous_source=None; errors=0
    for item in records:
        source=item['source']
        if 'event' in item:
            if item['event'] in ('connect','disconnect','tcp_session') or item['event'].startswith('command: cal'):
                parser=parser_factory(); previous_source=None; last_time=None; last_seq=None; epoch+=1
            continue
        if previous_source is not None and source!=previous_source:
            parser=parser_factory(); last_time=None; last_seq=None; epoch+=1
        previous_source=source
        try: lines=parser.feed(item['raw'])
        except ValueError:
            errors+=1; parser=parser_factory(); continue
        for line in lines:
            try:
                envelope=wireless_record.parse(line.decode('utf-8',errors='replace')) if source=='tcp' else None
                sample=parse_t1(envelope.telemetry if envelope else line.decode('utf-8',errors='replace'))
                if sample is None: continue
                stamp=item['time_s']
                if envelope:
                    stamp,rebooted=timeline.append(envelope)
                    if rebooted: epoch+=1; last_time=None
                if last_time is not None and stamp<last_time: epoch+=1
                if last_seq is not None and ((sample['seq']-last_seq)&0xffffffff)>=0x80000000: epoch+=1
                last_time=stamp; last_seq=sample['seq']
                yield {'time_s':stamp,'receipt_s':item['time_s'],'epoch':epoch,'source':source,
                       'sample':sample,'wireless':asdict(envelope) if envelope else None}
            except ValueError: errors+=1
    if stats is not None: stats['errors']=errors


def export_telemetry(directory, records, field_names):
    """Stream full T1/T2 fields and derived measurements; keep exports out of RAM."""
    directory=Path(directory)
    keys=('time_s','energy_J','load_W','actual_pset_W','vcap_V','vbus_V',
          'observed_dac','observed_swen','seq')
    measurement_fields=(*keys, *('reported_'+k for k in T2_EXTENSION_FIELDS), 'reported_power_model_revision', 'epoch')
    count=gaps=0; last_seq=last_epoch=None
    with (directory/'telemetry.csv').open('w',newline='',encoding='utf-8') as raw, \
         (directory/'measurements.csv').open('w',newline='',encoding='utf-8') as measured:
        full=csv.DictWriter(raw,fieldnames=['sample_time_s','receipt_time_s','epoch',*field_names,'power_model_revision'])
        derived=csv.DictWriter(measured,fieldnames=measurement_fields)
        full.writeheader();derived.writeheader()
        for r in records:
            s=r['sample'];epoch=r['epoch']
            full.writerow({'sample_time_s':r['time_s'],'receipt_time_s':r['receipt_s'],'epoch':epoch,**s,'power_model_revision':s.get('power_model_revision',2 if 'algo' in s else 1)})
            derived.writerow({**measurement_row(r['time_s'],s),'reported_power_model_revision':s.get('power_model_revision',2 if 'algo' in s else 1),'epoch':epoch})
            if last_seq is not None and epoch==last_epoch:
                delta=(s['seq']-last_seq)&0xffffffff
                if 1<delta<0x80000000:gaps+=delta-1
            last_seq,last_epoch=s['seq'],epoch;count+=1
    if not count:raise ValueError('No complete T1/T2 telemetry records available')
    return {'samples':count,'sequence_gaps':gaps,'full_telemetry_fields':len(field_names)+1}


def measurement_row(t,s):
    """Display only measurements/status reported by the controller; no estimation."""
    source='uart' if s['decision']==5 else 'can' if s['decision']==4 else None
    energy_valid=bool(source and s[source+'_e_valid'] and s[source+'_e_fresh'] and
                      not (source=='can' and s['can_e_disabled']))
    row = {'time_s':t,'energy_J':s[source+'_e'] if energy_valid else float('nan'),
            'load_W':s['vb_mV']*s['il_mA']/1e6,'actual_pset_W':s['pset_W'],
            'vcap_V':s['vc_mV']/1000,'vbus_V':s['vb_mV']/1000,
            'observed_dac':s['dac1_ch1'],'observed_swen':s['swen_out'],'seq':s['seq']}
    if 'algo' in s:
        row.update({'reported_'+key:s[key] for key in T2_EXTENSION_FIELDS if key in s})
    return row
