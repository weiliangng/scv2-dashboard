"""Read-only presentation of firmware decisions and bounded host-side stability evidence."""
from collections import deque
import time

GREY='#64748b';GREEN='#15803d';RED='#b91c1c';AMBER='#b45309';BLUE='#0369a1'


def transport_states(context, fresh, now):
    """Use cached enumeration/HTTP evidence; no OS or network I/O on the HUD cadence."""
    ports=context.get('usb_ports',())
    opened=context.get('serial_open',False)
    usb=(GREEN if opened and fresh else AMBER if ports or opened else GREY,
         'COM open + fresh telemetry' if opened and fresh else 'COM open; telemetry stale' if opened else
         'Enumerated: '+', '.join(ports) if ports else 'Not enumerated',
         'USB enumeration, COM ownership and fresh STM32 data are separate checks.')
    bridge=context.get('bridge')
    at=context.get('bridge_at')
    http_fresh=bridge is not None and at is not None and now-at<10
    wireless=context.get('using_tcp',False) and context.get('tcp_up',False) and fresh
    same_boot=bool(wireless and bridge and bridge.get('boot_id')==context.get('stream_boot_id'))
    proven=http_fresh or same_boot
    esp=(GREEN if wireless and proven else AMBER if proven or wireless else GREY,
         'Bridge + fresh STM32 stream' if wireless and proven else 'STM32 stream; bridge identity unchecked' if wireless else
         'Bridge responds; no STM32 stream' if http_fresh else 'Bridge not checked / stale',
         'ESP debug UART is receive-only. A fresh W1 stream proves the bridge is reachable; '
         'HTTP counters are a point-in-time snapshot. No physical Wi-Fi association is inferred from USB.')
    return {'usb':usb,'esp':esp}


def board_state(s, fresh):
    names=('cap','bus','load','can','uart')
    if not s or not fresh:return {n:(GREY,'Unknown / stale telemetry','Reconnect to see measured state; a transport outage does not prove a connector failed.') for n in names}
    cap=s['vc_mV']/1000;bus=s['vb_mV']/1000;limit=s['vcap_max_mV']/1000
    power=s['vb_mV']*s['il_mA']/1e6
    ratio=max(0,min(1,cap/max(.1,limit)))
    cap_color=RED if cap>=30 or s['fault_bits']&2 else AMBER if cap>limit else f'#{round(210*(1-ratio)+21*ratio):02x}{round(165*(1-ratio)+128*ratio):02x}2b'
    bus_bad=bool(s['uvlo'] or s['fault_bits']&1 or bus>=30)
    # Bus OVP is a firmware fault bit. Voltage is also shown without assuming cable insertion.
    ratio=max(0,min(1,power/300));load_color=BLUE if power<0 else f'#{round(21+164*ratio):02x}{round(128-100*ratio):02x}2b'
    link=bool(s.get('can_link',s.get('can_bus',0)))
    feedback=bool(s['can_p_valid'] and s['can_p_fresh'] and s['can_e_valid'] and s['can_e_fresh'] and not s['can_e_disabled'])
    uart_fresh=bool(s['uart_p_valid'] and s['uart_p_fresh'] and s['uart_e_valid'] and s['uart_e_fresh'])
    selected=s['decision']==5
    return {
        'cap':(cap_color,f'{cap:.2f} V / ceiling {limit:.2f} V',f"Cap current {s['io_mA']/1000:+.3f} A; {'SWEN off: firmware forces reported current to zero' if not s['swen_out'] else 'measured current'}. Current command {s['ic_mA']/1000:+.3f} A is separate. OVP 30 V."),
        'bus':(RED if bus_bad else GREEN,f'{bus:.2f} V; '+('UVLO / protection' if bus_bad else 'voltage accepted'), 'Uses firmware UVLO/fault state. Bus current is not independently measured; zero voltage is not proof of miswiring.'),
        'load':(load_color,f'{power:+.1f} W / {s["il_mA"]/1000:+.3f} A','Displayed power = measured Vbus × measured load current. Negative is regeneration. Instantaneous telemetry, not a power-quality test.'),
        'can':(GREEN if link and feedback else AMBER if link else GREY,'Link evidence + fresh P/E' if link and feedback else 'Link evidence; P/E unavailable' if link else 'No healthy-link evidence','Recent RX/ACK is not proof of physical insertion. Firmware does not expose a distinct bus-off reason here.'),
        'uart':(GREEN if selected and uart_fresh else GREY if link or uart_fresh else RED,'Selected / fresh' if selected and uart_fresh else 'Standby' if link or uart_fresh else 'No usable external source','Fresh UART power AND energy have priority over CAN. This is the external command UART, not the ESP debug UART.'),
    }


def source_text(s,fresh):
    if not s or not fresh:return 'Active input: unknown — waiting for fresh board telemetry'
    decision=s['decision'];phase=s.get('feedback',0)
    selected={0:'protection',1:'idle / UVLO',2:'no source',3:'manual',4:'CAN',5:'UART',6:'measurement mode',7:'direct GPIO'}.get(decision,'unknown')
    if decision==4:selected={2:'CAN startup default (50 W)',3:'held CAN budget (last − 5 W)',4:'CAN energy intentionally disabled',5:'CAN command disabled'}.get(phase,'CAN')
    flags=s.get('learn_flags',0)
    effective=s.get('held_budget_mW',s['pset_W']*1000)/1000-(5 if decision==4 and phase==3 else 0)
    learning='local identifier: see L1' if s.get('power_model_revision')==4 else f"learning {'armed' if flags&1 else 'held'}"
    return (f"Active input: {selected} · budget {effective:.1f} W · PI {'active' if flags&64 else 'held'} · "
            f"{learning} · burst {'active' if flags&128 else 'inactive'} · SWEN {'ON' if s['swen_out'] else 'OFF'}")


class CalibrationProgress:
    """A UI heuristic, never a calibration fit. No idle-time completion timer.

    T2 is a snapshot, not the original regression observation. Require a single
    observed count increment and a recent accepted D1 window; otherwise omit it.
    D1 can lag T2 by a second, so this is deliberately labelled sampled evidence.
    """
    def __init__(self):self.reset()

    def reset(self):
        self.uid=None;self.last=None;self.last_time=None
        self.points={d:deque(maxlen=20) for d in ('p','n')}

    def identity(self,uid):
        if self.uid is not None and self.uid!=uid:self.reset()
        self.uid=uid

    def observe(self,s,d,diagnostic_age=99):
        if 'learn_accept' not in s:return
        stamp=s['controller_ms'];key=(s['learn_accept'],s['windows_p'],s['windows_n'])
        old=self.last
        if self.last_time is not None and stamp<self.last_time:self.reset();old=None
        if old and any(a<b for a,b in zip(key,old)):self.reset();old=None
        self.last=key;self.last_time=stamp
        if not old or key[0]-old[0]!=1:return
        if not d or diagnostic_age>3 or d['last_rejection'] or d['weight_ppm']<=0:return
        if s.get('feedback')!=1 or not s.get('swen_out'):return
        for i,(suffix,bit) in enumerate((('p',1),('n',2)),start=1):
            if key[i]-old[i]==1 and d['gain_eligible']&bit:
                self.points[suffix].append((s[f'gain_{suffix}_ppm']/1e6,s[f'offset_{suffix}_uA']/1e6))

    def summary(self,s,d,fresh=True):
        if not fresh or not s:return 'Waiting for fresh T2 and D1; idle time never advances readiness.'
        if s.get('power_model_revision')==4:return 'Referee regression removed. Inspect charge/discharge lock, gates and residuals on LT8708 debug; PI trim alone cannot establish local accuracy.'
        if not d:return 'Waiting for D1 evidence. A flat gain of 1.0 is not identification.'
        notes=[]
        for suffix,bit,label in (('p',1,'Charge'),('n',2,'Discharge')):
            pts=self.points[suffix]
            if not d['gain_eligible']&bit:state='needs varied current / gain evidence'
            elif len(pts)<20:state=f'collecting sampled updates {len(pts)}/20'
            else:
                gr=max(x[0] for x in pts)-min(x[0] for x in pts);br=max(x[1] for x in pts)-min(x[1] for x in pts)
                bounded=any(g<=.800001 or g>=1.199999 or abs(b)>=1.499999 for g,b in pts)
                residual_ok=d['sigma_mJ']>0 and abs(d['residual_mJ'])<=3*d['sigma_mJ']
                state='stable on observed data — validation needed' if gr<.005 and br<.02 and not bounded and residual_ok else 'learning / residual or bound check needed'
            notes.append(f'{label}: {state}')
        return '; '.join(notes)+'. UI heuristic only; retained old evidence can also make parameters move slowly. Validate a separate load run.'
