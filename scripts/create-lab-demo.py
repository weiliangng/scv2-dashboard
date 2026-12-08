"""Create a clearly labeled synthetic robot-format session for testing Test Lab."""
import argparse
from dataclasses import asdict
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from lab_core import SessionRecorder
from scv2_sim.model import Config, dashboard_contract
from scv2_sim.run import simulate, write_t1


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='New session directory')
    parser.add_argument('--duration',type=float,default=30)
    args=parser.parse_args()
    cfg=Config(duration=args.duration)
    rows,_,summary=simulate(cfg,'legacy')
    # Reuse exactly the tested firmware-facing T1 serializer.
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/'legacy.t1'
        write_t1(path,rows,'legacy',dashboard_contract(ROOT/'src/scv2_dashboard.py'))
        lines=path.read_text().splitlines()
    recorder=SessionRecorder()
    recorder.start(args.output,{'label':'SYNTHETIC DEMO - not a robot capture','source':'tcp',
                   'config':asdict(cfg),'injected_truth':summary})
    for start in range(0,len(lines),10):
        stop=min(len(lines),start+10)
        prepared=round(rows[stop-1]['time_s']*1e6)+100000
        chunk=''.join(f'W1,1,{round(rows[i]["time_s"]*1e6)},{prepared},0,{lines[i]}\n' for i in range(start,stop))
        recorder.record('tcp',chunk.encode('ascii'),recorder.origin+prepared/1e6)
    recorder.stop()
    if recorder.error or recorder.dropped: raise RuntimeError(f'Capture failure: {recorder.error}, drops {recorder.dropped}')
    print('Synthetic session:',args.output)


if __name__=='__main__': main()
