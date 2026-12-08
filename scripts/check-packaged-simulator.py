"""Exercise real weighted learning through the packaged controller IPC entrypoint."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import secrets
import socket
import subprocess

from scv2_sim.model import Config


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--exe',type=Path,default=Path('SCV2-Dashboard.exe'))
    ap.add_argument('--output',type=Path,default=Path('.build/packaged-controller-check.json'))
    args=ap.parse_args()
    cfg=Config(duration=5,learning_observer='weighted')
    with socket.socket() as server:
        server.bind(('127.0.0.1',0));server.listen(1);server.settimeout(30)
        token=secrets.token_hex(24)
        proc=subprocess.Popen([str(args.exe.resolve()),'--controller-simulator',
            str(server.getsockname()[1]),token],creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            with server.accept()[0] as conn:
                conn.settimeout(120)
                stream=conn.makefile('r',encoding='utf-8')
                hello=json.loads(stream.readline());assert hello==dict(type='hello',token=token)
                conn.sendall((json.dumps(dict(config=asdict(cfg),mode='adaptive',inputs=[24,25,80],
                    experiment=None,compare=False,trace=None))+'\n').encode())
                count=0;summary=None
                for line in stream:
                    message=json.loads(line)
                    if message['type']=='error':raise RuntimeError(message['message'])
                    if message['type']=='rows':count+=len(message['values'])
                    if message['type']=='result':
                        summary=message['summary'];conn.sendall(b'{"type":"ack"}\n');break
                assert count==500,count
                assert summary['controller_backend']=='native',summary
                assert sum(summary['accepted_windows'])>0,summary
                assert max(abs(v) for v in summary['final_offsets_A'])>.01,summary
                result=dict(rows=count,backend=summary['controller_backend'],
                    accepted_windows=summary['accepted_windows'],offsets_A=summary['final_offsets_A'],
                    buffer_never_zero=summary['buffer_never_zero'])
                args.output.parent.mkdir(parents=True,exist_ok=True)
                args.output.write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
            assert proc.wait(timeout=15)==0
        finally:
            if proc.poll() is None:proc.terminate();proc.wait(timeout=10)


if __name__=='__main__':main()
