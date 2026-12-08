"""UI-side simulator transport. The controller state lives only in the child process."""
import json
from pathlib import Path
import secrets
import select
import socket
import subprocess
import sys
import threading
import time

from PySide6 import QtCore
from scv2_sim.settings import (default_settings, noisy_linear_settings,
                               load_case_catalog, load_case_settings)


class SimulationWorker(QtCore.QThread):
    progress=QtCore.Signal(int)
    result=QtCore.Signal(object)
    failed=QtCore.Signal(str)

    def __init__(self,cfg,mode,live_inputs,trace=None,experiment=None,compare=False):
        super().__init__(); self.cfg=cfg; self.mode=mode; self.fixed_inputs=tuple(live_inputs()); self.trace=trace
        self.stop_event=threading.Event(); self.process=None
        self.experiment=experiment; self.compare=compare

    def run(self):
        rows=[]; frozen=[]; proc=None
        try:
            with socket.socket() as server:
                server.bind(('127.0.0.1',0)); server.listen(1); server.settimeout(.1)
                token=secrets.token_hex(24)
                args=[sys.executable]
                if not getattr(sys,'frozen',False): args.append(str(Path(__file__).with_name('scv2_dashboard.py')))
                args+=['--controller-simulator',str(server.getsockname()[1]),token]
                if self.stop_event.is_set(): return
                proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                self.process=proc
                deadline=time.monotonic()+20
                while not self.stop_event.is_set():
                    try: connection,_=server.accept(); break
                    except TimeoutError:
                        if proc.poll() is not None: raise RuntimeError(f'Simulator exited during startup ({proc.returncode})')
                        if time.monotonic()>deadline: raise TimeoutError('Simulator startup timed out')
                else: return
                with connection:
                    connection.setblocking(True); buffer=b''; started=False; sent_stop=False
                    stop_deadline=None
                    def send(value): connection.sendall((json.dumps(value)+'\n').encode('utf-8'))
                    while True:
                        if self.stop_event.is_set() and started and not sent_stop:
                            send({'type':'stop'}); sent_stop=True; stop_deadline=time.monotonic()+2
                        if stop_deadline is not None and time.monotonic()>stop_deadline: break
                        if not select.select([connection],[],[],.1)[0]:
                            if proc.poll() is not None: raise RuntimeError('Simulator disconnected before completing')
                            continue
                        raw=connection.recv(65536)
                        if not raw: break
                        buffer+=raw
                        while b'\n' in buffer:
                            line,buffer=buffer.split(b'\n',1); event=json.loads(line)
                            kind=event['type']
                            if not started:
                                if kind!='hello' or event['token']!=token: raise ValueError('Unexpected simulator handshake')
                                send({'config':self.cfg,'mode':self.mode,'inputs':self.fixed_inputs,'trace':self.trace,
                                      'experiment':self.experiment,'compare':self.compare})
                                started=True
                            elif kind=='progress':
                                self.progress.emit(event['percent'])
                            elif kind=='rows':
                                (frozen if event.get('series')=='frozen' else rows).extend(event['values'])
                            elif kind=='result':
                                send({'type':'ack'})
                                summary=event['summary']
                                if frozen: summary['comparison_rows']=frozen
                                self.result.emit((rows,event['events'],summary)); return
                            elif kind=='stopped':
                                send({'type':'ack'}); return
                            elif kind=='error':
                                send({'type':'ack'}); raise RuntimeError(event['message'])
        except Exception as exc:
            if not self.stop_event.is_set(): self.failed.emit(str(exc))
        finally:
            if proc is not None:
                try: proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.terminate(); proc.wait(timeout=2)


def verify_simulator_process():
    """Exercise the same IPC path from source and from the windowed packaged EXE."""
    app=QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    cfg=default_settings(); cfg['duration']=.05
    worker=SimulationWorker(cfg,'adaptive',lambda:(24,25,80))
    results=[]; errors=[]
    worker.result.connect(results.append); worker.failed.connect(errors.append)
    worker.start(); deadline=time.monotonic()+20
    while worker.isRunning() and time.monotonic()<deadline:
        app.processEvents(); worker.wait(10)
    app.processEvents()
    if worker.isRunning():
        worker.stop_event.set(); worker.wait(3000)
        raise RuntimeError('Controller simulator IPC self-test timed out')
    if errors or not results: raise RuntimeError('Controller simulator self-test failed: '+str(errors))
    assert results[0][2]['controller_state']['origin']=='stm32-controller-model'
    assert worker.process.pid!=__import__('os').getpid()
