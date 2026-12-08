"""Isolated STM32 controller/plant simulator process. No dashboard objects or board I/O."""
import json
import socket
import threading


def run_controller_process(port,token):
    from scv2_sim.model import Config
    from scv2_sim.run import simulate
    from scv2_sim.experiments import run_experiment
    with socket.create_connection(('127.0.0.1',int(port)),timeout=15) as sock:
        sock.settimeout(None)
        reader=sock.makefile('r',encoding='utf-8')
        def send(value): sock.sendall((json.dumps(value,separators=(',',':'))+'\n').encode('utf-8'))
        send({'type':'hello','token':token})
        request=json.loads(reader.readline())
        cfg=Config(**request['config']); mode=request['mode']
        fixed_inputs=tuple(request['inputs']); stop=threading.Event(); acknowledged=threading.Event()
        trace=request.get('trace')
        experiment=request.get('experiment'); compare=bool(request.get('compare') and experiment=='retention' and mode=='adaptive')
        def commands():
            try:
                for line in reader:
                    item=json.loads(line)
                    if item['type']=='ack': acknowledged.set(); break
                    if item['type']=='stop': stop.set(); break
            except (ValueError,OSError): pass
            finally: stop.set()
        control=threading.Thread(target=commands,daemon=True); control.start()
        if trace:
            import bisect
            times,values=trace
            def inputs(t):
                i=max(0,min(len(times)-1,bisect.bisect_right(times,t)-1))
                value=values[i]
                return value if t-times[i]<=.05 else (*value[:3],False,False,*value[5:])
        elif cfg.profile=='noisy_linear':
            inputs=None  # Profile/noise generator belongs to the simulator, not the UI.
        else:
            def inputs(t): return fixed_inputs
        next_percent=0
        def progress(value,baseline=False):
            nonlocal next_percent
            fraction=value['time_s']/cfg.duration
            percent=min(99,int((.5+.5*fraction if baseline else .5*fraction if compare else fraction)*100))
            if percent>=next_percent:
                send({'type':'progress','percent':percent})
                next_percent=percent+1
        try:
            frozen=[]
            if experiment=='retention':
                rows,events,summary,frozen=run_experiment(cfg,mode,experiment,compare,on_row=progress,
                    cancelled=stop.is_set,on_comparison_row=lambda row:progress(row,True))
            else:
                rows,events,summary=simulate(cfg,mode,inputs=inputs,on_row=progress,cancelled=stop.is_set)
                from dataclasses import asdict
                summary['run_configuration']=asdict(cfg)
                summary['injected_truth']=dict(gains=list(cfg.gains),offsets_A=list(cfg.offsets))
            # Transfer trajectories only after calculation completes. Bounded frames
            # avoid one huge JSON line and quadratic receive-buffer copying.
            for start in range(0,len(rows),500):
                if stop.is_set(): raise InterruptedError('Simulation stopped')
                send({'type':'rows','values':rows[start:start+500]})
            for start in range(0,len(frozen),500):
                if stop.is_set(): raise InterruptedError('Simulation stopped')
                send({'type':'rows','series':'frozen','values':frozen[start:start+500]})
            send({'type':'result','events':events,'summary':summary})
        except InterruptedError: send({'type':'stopped'})
        except Exception as exc: send({'type':'error','message':str(exc)})
        finally:
            acknowledged.wait(2)
            sock.shutdown(socket.SHUT_RDWR)
            reader.close()
    return 0
