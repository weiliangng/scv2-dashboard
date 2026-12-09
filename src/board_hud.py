"""Painted board instruments, driven by the existing energy-bar refresh only."""
from collections import deque
from dataclasses import dataclass
import math

from PySide6 import QtCore, QtGui, QtWidgets
from setup_backend import resource
from setup_state import board_state, transport_states, source_text, GREY, GREEN, RED, AMBER, BLUE

INK='#e5edf6';MUTED='#91a3b8';TRACK='#283749';PANEL='#111722'


def _cubic_bezier(p0,c0,c1,p1,steps=80):
    pts=[]
    for i in range(steps+1):
        t=i/steps;u=1-t
        pts.append((u**3*p0[0]+3*u**2*t*c0[0]+3*u*t**2*c1[0]+t**3*p1[0],
                    u**3*p0[1]+3*u**2*t*c0[1]+3*u*t**2*c1[1]+t**3*p1[1]))
    return pts


def _multi_bezier(nodes,steps=64):
    pts=[]
    for i in range(len(nodes)-1):
        p0,_,d0,h0=nodes[i];p1,d1,_,h1=nodes[i+1]
        seg=_cubic_bezier(p0,(p0[0]+d0[0]*h0,p0[1]+d0[1]*h0),(p1[0]-d1[0]*h1,p1[1]-d1[1]*h1),p1,steps)
        pts.extend(seg[1:] if i>0 else seg)
    return pts


def _resample_path(raw_pts,step=4.0):
    """Resample polyline into uniform arc-length steps (normalized to 3120x1400)."""
    cum=[0.0]
    for a,b in zip(raw_pts,raw_pts[1:]):
        cum.append(cum[-1]+math.hypot(b[0]-a[0],b[1]-a[1]))
    total=cum[-1]
    out=[];j=0;s=0.0
    while s<=total:
        while j<len(cum)-2 and cum[j+1]<s:j+=1
        seg=max(1e-6,cum[j+1]-cum[j]);t=(s-cum[j])/seg
        x=raw_pts[j][0]+t*(raw_pts[j+1][0]-raw_pts[j][0])
        y=raw_pts[j][1]+t*(raw_pts[j+1][1]-raw_pts[j][1])
        out.append((x/3120.0,y/1400.0))
        s+=step
    return out,total


pcb_trace_points={
    'cap':  ((1034.3/3120,492.2/1400),(998.1/3120,466.1/1400),(209.6/3120,466.1/1400),(209.6/3120,140.9/1400),(1133.6/3120,140.9/1400),(1236.1/3120,144.4/1400)),
    'load': ((1034.3/3120,492.2/1400),(1034.3/3120,318.4/1400),(1236.1/3120,318.4/1400)),
    'bat':  ((1236.1/3120,492.2/1400),(1034.3/3120,492.2/1400)),
}


def _build_power_paths():
    pcb={k:[(nx*3120.0,ny*1400.0) for nx,ny in pts] for k,pts in pcb_trace_points.items()}
    # 1. Cap/Converter branch: J_bus -> L1/bridge loop -> CN1 -> Supercap Bank (+ = charging cap)
    cn1_mid=(1333.2,144.4);bnk_mid=(1645.3,311.4);h_cap=(bnk_mid[0]-cn1_mid[0])*0.48
    cap_wire=_cubic_bezier(cn1_mid,(cn1_mid[0]+h_cap,cn1_mid[1]),(bnk_mid[0]-h_cap,bnk_mid[1]),bnk_mid)
    cap_raw=pcb['cap']+[cn1_mid]+cap_wire[1:]+[(1735.8,311.4)]
    # 2. Load branch: J_bus -> R1 -> U1 -> M3508 Motor (+ = motor consuming power)
    u1_mid=(1393.2,318.4)
    load_wire=_multi_bezier([
        (u1_mid,(1,0),(1,0),120),
        ((1750.0,675.0),(1,0),(1,0),120),
        ((2520.0,675.0),(1,0),(1,0),45),
        ((2621.0,591.2),(0,-1),(0,-1),40),
        ((2744.7,507.3),(1,0),(1,0),45),
    ])
    load_raw=pcb['load']+[u1_mid]+load_wire[1:]
    # 3. Battery branch: M600 Battery -> CN2 -> J_bus (+ = battery supplying power)
    cn2_mid=(1333.0,492.2)
    bat_wire=_multi_bezier([
        ((1761.2,940.3),(-0.94,-0.34),(-0.94,-0.34),100),
        ((1540.0,765.0),(-0.50,-0.865),(-0.50,-0.865),120),
        (cn2_mid,(-1,0),(-1,0),110),
    ])
    bat_raw=bat_wire+pcb['bat']
    return {'cap':_resample_path(cap_raw),'load':_resample_path(load_raw),'bat':_resample_path(bat_raw)}


POWER_PATHS=_build_power_paths()

def instrument_color(value):
    """Keep semantic hues legible against the dark instrument panel."""
    palette={GREY:'#8193ab',GREEN:'#4ade80',RED:'#fb7185',AMBER:'#fbbf24',BLUE:'#38bdf8'}
    if value in palette:return QtGui.QColor(palette[value])
    c=QtGui.QColor(value)
    if value not in (INK,MUTED) and c.value()<210:c=c.lighter(round(210/max(1,c.value())*100))
    return c


@dataclass(frozen=True)
class Dial:
    title: str
    value: float | None
    unit: str
    low: float
    high: float
    color: str
    detail: str


class BoardInstruments(QtWidgets.QWidget):
    # Relationship background cards on the 3120x1400 canvas (hardware + dial).
    GROUPS=(
        (1655/3120, 20/1400, 925/3120, 585/1400),   # Supercap Bank + CAPACITOR
        (1655/3120, 745/1400, 925/3120, 615/1400),  # M600 Battery + DC BUS
        (2645/3120, 20/1400, 450/3120, 1340/1400),  # M3508 Motor + LOAD
    )
    # Center-aligned, uniform-size (415x540) dials paired with their hardware.
    DIAL_LAYOUT={
        'cap':  (2145/3120, 42/1400,  415/3120, 540/1400),
        'bus':  (2145/3120, 782/1400, 415/3120, 540/1400),
        'load': (2662/3120, 782/1400, 415/3120, 540/1400),
    }
    # Uniform-height (180 px) bottom status boxes shifted left to avoid wire overlaps.
    BOX_LAYOUT={
        'esp':     (40/3120,  1175/1400, 350/3120, 180/1400),
        'usb':     (430/3120, 1175/1400, 350/3120, 180/1400),
        'command': (820/3120, 1175/1400, 780/3120, 180/1400),
    }
    # Clean schematic leader lines from PCB connector pins (1280x1045 at 40,45) to boxes.
    LEADERS=(
        ('esp',  ((853,1028), (853,1100), (215,1100), (215,1175))),
        ('usb',  ((1013,1010),(1013,1142),(605,1142), (605,1175))),
        ('can',  ((1205,914), (1300,914), (1300,1142),(1055,1142),(1055,1175))),
        ('can',  ((1205,1022),(1300,1022))),
        ('uart', ((1207,667), (1445,667), (1445,1175))),
    )

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(280);self.setMinimumHeight(420)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,QtWidgets.QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Live board gauges and status lights')
        self.pixmap=QtGui.QPixmap(str(resource('assets/system-wiring.png')))
        if self.pixmap.isNull():raise RuntimeError('Board HUD image is missing')
        self._scaled=QtGui.QPixmap();self._scale_key=None
        self._grid=QtGui.QPixmap();self._grid_key=None
        self.states={};self.dials={};self.lights={};self.source='NO DATA';self.source_color=GREY
        self.budget='— W';self.arb_energy='— J';self.arb_power='— W'
        self.detail='Waiting for telemetry';self.hitboxes=[];self.focus_index=0;self.fresh=False
        self._energy_hist=deque(maxlen=32);self._de_dt=0.0;self._anim_now=None
        self._dot_phase={'cap':0.0,'load':0.0,'bat':0.0}
        self._shaft_angle=0.0
        self.branch_power={'cap':0.0,'load':0.0,'bat':0.0,'bat_mode':'stale'}
        self.set_frame(None,None,False,{},0)

    def set_frame(self,s,v,fresh,context,now):
        self.fresh=fresh
        self.states=board_state(s,fresh)|transport_states(context,fresh,now)
        self.detail=source_text(s,fresh)
        def dial(key,title,value,unit,low,high,detail):
            self.dials[key]=Dial(title,value if fresh else None,unit,low,high,self.states[key][0],detail)
        cap=v.voltage_v if v else 0;load=v.load_w if v else 0;current=v.current_a if v else 0
        dial('cap','CAPACITOR',cap,'V',0,30,f'{current:+.2f} A  /  MAX {(s or {}).get("vcap_max_mV",0)/1000:.1f} V')
        dial('bus','DC BUS',(s or {}).get('vb_mV',0)/1000,'V',0,30,
             'UVLO' if s and s.get('uvlo') else 'OVERVOLTAGE' if s and s.get('fault_bits',0)&1 else 'VOLTAGE OK')
        dial('load','LOAD',load,'W',-100,300,f'{(s or {}).get("il_mA",0)/1000:+.2f} A'+('  REGEN' if load<0 else ''))
        for key,name in (('can','CAN'),('uart','UART'),('usb','USB COM'),('esp','WI-FI')):
            color,text,tip=self.states[key]
            if key=='can':
                short=('P/E FRESH' if color==GREEN else 'PACKETS MISSING' if color==AMBER else ('NO LINK' if fresh else 'UNKNOWN'))
            elif key=='uart':
                short=('SELECTED' if color==GREEN else 'STANDBY' if color==GREY and fresh else ('NO SOURCE' if fresh else 'UNKNOWN'))
            elif key=='usb':
                short=('STREAMING' if color==GREEN else 'ENUMERATED' if color==AMBER and not context.get('serial_open') else 'STALE' if context.get('serial_open') else 'OFFLINE')
            else:
                using_tcp=context.get('using_tcp',False);tcp_up=context.get('tcp_up',False)
                bridge=context.get('bridge');at=context.get('bridge_at')
                http_fresh=bridge is not None and at is not None and now-at<10
                if color==GREEN:short='STREAMING'
                elif color==AMBER:
                    short=('NO TELEMETRY' if using_tcp and tcp_up and not fresh else
                           'BRIDGE READY' if http_fresh and not (using_tcp and tcp_up) else
                           'UNVERIFIED')
                else:
                    short='RECONNECTING' if using_tcp and not tcp_up else 'DISCONNECTED'
            self.lights[key]=(name,short,color,tip+'\n'+text)
        flags=(s or {}).get('learn_flags',0)
        for key,name,on,color in (
            ('swen','SWITCHING',bool((s or {}).get('swen_out')),GREEN),
            ('pi','PI',bool(flags&64),GREEN),('learn','LEARNING',bool(flags&1),GREEN),
            ('burst','BURST',bool(flags&128),AMBER),
            ('fault','PROTECTION',bool((s or {}).get('fault_latched') or (s or {}).get('uvlo')),RED)):
            self.lights[key]=(name,'ON' if on else 'OFF',color if fresh and on else GREY,
                              self.detail if fresh else 'Telemetry unavailable / stale')
        decision=(s or {}).get('decision',2);phase=(s or {}).get('feedback',0)
        self.source={0:'PROTECTION',1:'IDLE / UVLO',2:'NO SOURCE',3:'MANUAL',4:'CAN',5:'UART',6:'MEASURE',7:'DIRECT GPIO'}.get(decision,'UNKNOWN') if fresh else 'NO LIVE DATA'
        if fresh and decision==4:self.source={2:'CAN · DEFAULT 50 W',3:'CAN · HELD −5 W',4:'CAN · ENERGY OFF',5:'CAN · DISABLED'}.get(phase,'CAN')
        budget=(s or {}).get('held_budget_mW',(s or {}).get('pset_W',0)*1000)/1000-(5 if decision==4 and phase==3 else 0)
        self.budget=f'{budget:g} W' if fresh else '— W'
        self.source_color=AMBER if fresh and phase in (2,3) else GREEN if fresh and decision in (4,5) else GREY
        if fresh and s:
            if decision==5 and s.get('uart_p_valid') and s.get('uart_p_fresh'):
                self.arb_power=f"{s['uart_p']} W"
            elif decision==3 and s.get('man_p_valid'):
                self.arb_power=f"{s['man_p']} W"
            else:
                self.arb_power=self.budget
            if decision==5:
                self.arb_energy=f"{s['uart_e']} J" if s.get('uart_e_valid') and s.get('uart_e_fresh') else '— J'
            elif decision==4:
                if s.get('can_e_disabled'):self.arb_energy='E OFF'
                elif s.get('can_e_valid') and s.get('can_e_fresh'):self.arb_energy=f"{s['can_e']} J"
                else:self.arb_energy='— J'
            else:
                self.arb_energy='— J'
        else:
            self.arb_power='— W';self.arb_energy='— J'
        self._update_power_flow(s,v,fresh,now)
        self.setAccessibleDescription(self.detail+'; '+'; '.join(k+': '+x[1] for k,x in self.states.items()))

    def _update_power_flow(self,s,v,fresh,now):
        dt=0.0 if self._anim_now is None or now<self._anim_now else min(0.1,now-self._anim_now)
        self._anim_now=now
        if not fresh or not s:
            self._energy_hist.clear();self._de_dt=0.0
            self.branch_power={'cap':0.0,'load':0.0,'bat':0.0,'bat_mode':'stale'}
            return
        p_load=v.load_w if v else s['vb_mV']*s['il_mA']/1_000_000.0
        p_cap=v.voltage_v*v.current_a if v else s['vc_mV']*s['io_mA']/1_000_000.0
        p_sum=p_load+p_cap
        decision=s.get('decision',2);phase=s.get('feedback',0)
        p_limit=None;ref_e=None
        if decision==5 and all(s.get(k) for k in ('uart_p_valid','uart_p_fresh','uart_e_valid','uart_e_fresh')):
            p_limit=float(s['uart_p']);ref_e=float(s['uart_e'])
        elif decision==4:
            if phase in (2,3):
                p_limit=s.get('held_budget_mW',s.get('pset_W',0)*1000)/1000.0-(5.0 if phase==3 else 0.0)
            elif s.get('can_p_valid') and s.get('can_p_fresh'):
                p_limit=float(s['can_p'])
            if s.get('can_e_valid') and s.get('can_e_fresh') and not s.get('can_e_disabled'):
                ref_e=float(s['can_e'])
        unbounded=ref_e is not None and 0.0<ref_e<60.0
        if unbounded:
            if self._energy_hist and now<self._energy_hist[-1][0]:self._energy_hist.clear()
            if not self._energy_hist or now-self._energy_hist[-1][0]>=0.01:
                self._energy_hist.append((now,ref_e))
            while len(self._energy_hist)>2 and now-self._energy_hist[0][0]>0.6:
                self._energy_hist.popleft()
        else:
            self._energy_hist.clear();self._de_dt=0.0
        if p_limit is not None and unbounded and (abs(p_sum)>3.0 or len(self._energy_hist)>=2):
            if len(self._energy_hist)>=2 and self._energy_hist[-1][0]-self._energy_hist[0][0]>=0.12:
                raw_de=(self._energy_hist[-1][1]-self._energy_hist[0][1])/(self._energy_hist[-1][0]-self._energy_hist[0][0])
                self._de_dt=0.7*self._de_dt+0.3*raw_de
            p_bat=p_limit-self._de_dt
            bat_mode='referee P_limit - dE/dt'
        else:
            p_bat=p_sum;bat_mode='sum Vbus*Iload + Vcap*Icap'
        self.branch_power={'cap':p_cap,'load':p_load,'bat':p_bat,'bat_mode':bat_mode}
        for k,pw in (('cap',p_cap),('load',p_load),('bat',p_bat)):
            if abs(pw)>=1.0:
                speed=math.copysign(min(320.0,28.0+1.15*abs(pw)),pw)
                self._dot_phase[k]=(self._dot_phase[k]+speed*dt)%44.0
        if abs(p_load)>=1.0:
            omega=math.copysign(min(18.0,1.5+0.065*abs(p_load)),p_load)
            self._shaft_angle=(self._shaft_angle+omega*dt)%(2.0*math.pi)

    def regions(self):
        w=self.width();h=self.height();pad=12;footer=38
        if w>=760:
            space=QtCore.QRectF(pad,10,w-2*pad,max(120,h-footer-16))
            board=self.board_rect(space)
            norm=lambda nx,ny,nw,nh:QtCore.QRectF(board.x()+nx*board.width(),board.y()+ny*board.height(),nw*board.width(),nh*board.height())
            groups=[norm(*g) for g in self.GROUPS]
            dials=[norm(*self.DIAL_LAYOUT[k]) for k in ('cap','bus','load')]
            boxes={k:norm(*self.BOX_LAYOUT[k]) for k in ('esp','usb','command')}
        else:
            gauge_h=134
            dials=[QtCore.QRectF(pad+i*(w-2*pad)/3,10,(w-2*pad)/3,gauge_h) for i in range(3)]
            space=QtCore.QRectF(pad,14+gauge_h,w-2*pad,max(100,h-footer-gauge_h-152))
            board=self.board_rect(space)
            groups=[]
            row_y=h-footer-130;half=(w-2*pad-8)/2
            boxes={
                'esp':QtCore.QRectF(pad,row_y,half,54),
                'usb':QtCore.QRectF(pad+half+8,row_y,half,54),
                'command':QtCore.QRectF(pad,row_y+62,w-2*pad,58),
            }
        return board,groups,dials,boxes

    def resizeEvent(self,event):
        super().resizeEvent(event)
        desired=420 if self.width()>=760 else 660 if self.width()>=600 else 680
        if self.minimumHeight()!=desired:self.setMinimumHeight(desired)

    def board_rect(self,space):
        size=self.pixmap.size().scaled(space.size().toSize(),QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        return QtCore.QRectF(space.center().x()-size.width()/2,space.center().y()-size.height()/2,size.width(),size.height())

    def text(self,p,rect,text,size=11,color=INK,bold=False,align=QtCore.Qt.AlignmentFlag.AlignCenter):
        f=self.font();f.setPointSizeF(size);f.setBold(bold);p.setFont(f);p.setPen(instrument_color(color));p.drawText(rect,align,text)

    def paint_grid(self,p,board):
        dpr=self.devicePixelRatioF()
        gkey=(self.width(),self.height(),round(board.x()),round(board.y()),round(board.width()),dpr)
        if self._grid_key!=gkey:
            pm=QtGui.QPixmap(round(self.width()*dpr),round(self.height()*dpr))
            pm.setDevicePixelRatio(dpr);pm.fill(QtCore.Qt.GlobalColor.transparent)
            gp=QtGui.QPainter(pm);gp.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            clip=QtGui.QPainterPath();clip.addRoundedRect(QtCore.QRectF(0,0,self.width(),self.height()),16,16)
            gp.setClipPath(clip);gp.fillRect(self.rect(),QtGui.QColor(PANEL))
            step=max(12.0,board.width()*(50.0/3120.0))
            ox=board.x()%step;oy=board.y()%step
            major_phase_x=round((board.x()-ox)/step);major_phase_y=round((board.y()-oy)/step)
            minor_lines=[];major_lines=[]
            x=ox;idx=0
            while x<self.width():
                (major_lines if (idx-major_phase_x)%4==0 else minor_lines).append(QtCore.QLineF(x,0,x,self.height()))
                x+=step;idx+=1
            y=oy;idx=0
            while y<self.height():
                (major_lines if (idx-major_phase_y)%4==0 else minor_lines).append(QtCore.QLineF(0,y,self.width(),y))
                y+=step;idx+=1
            gp.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing,False)
            gp.setPen(QtGui.QPen(QtGui.QColor('#17202e'),1));gp.drawLines(minor_lines)
            gp.setPen(QtGui.QPen(QtGui.QColor('#1e293b'),1));gp.drawLines(major_lines)
            gp.end()
            self._grid=pm;self._grid_key=gkey
        p.drawPixmap(0,0,self._grid)

    def paintEvent(self,event):
        p=QtGui.QPainter(self);p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self.hitboxes=[]
        board,groups,dial_rects,boxes=self.regions()
        self.paint_grid(p,board)
        for gr in groups:
            p.setPen(QtGui.QPen(QtGui.QColor(37,55,80,190),1));p.setBrush(QtGui.QColor(18,30,48,185))
            p.drawRoundedRect(gr,12,12)
        if self.width()>=760:
            self.paint_leaders(p,board)
        key=(round(board.width()),round(board.height()),self.devicePixelRatioF())
        if self._scale_key!=key:
            self._scaled=self.pixmap.scaled(round(board.width()*key[2]),round(board.height()*key[2]),QtCore.Qt.AspectRatioMode.KeepAspectRatio,QtCore.Qt.TransformationMode.SmoothTransformation)
            self._scaled.setDevicePixelRatio(key[2]);self._scale_key=key
        p.drawPixmap(board.topLeft(),self._scaled)
        self.paint_motor_shaft(p,board)
        self.paint_power_flow(p,board)
        for (key,d),r in zip(self.dials.items(),dial_rects):self.paint_dial(p,key,d,r,bool(groups))
        for key in ('esp','usb'):self.paint_light(p,key,boxes[key])
        self.paint_command_box(p,boxes['command'])
        self.paint_footer(p)
        if self.hasFocus() and self.hitboxes:
            r,_,_=self.hitboxes[self.focus_index%len(self.hitboxes)]
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush);p.setPen(QtGui.QPen(QtGui.QColor('#e2e8f0'),1,QtCore.Qt.PenStyle.DashLine));p.drawRoundedRect(r,4,4)

    def paint_motor_shaft(self,p,board):
        cx=board.x()+(2873.0/3120.0)*board.width()
        rx=(24.0/3120.0)*board.width()
        y0=board.y()+(68.0/1400.0)*board.height()
        y1=board.y()+(193.0/1400.0)*board.height()
        h=y1-y0
        if rx<2.0 or h<6.0:return
        # Rotating keyway/flat on the front face of the silver shaft cylinder
        c0=math.cos(self._shaft_angle)
        if c0>-0.1:
            x0=cx+rx*0.72*math.sin(self._shaft_angle)
            kw=max(2.0,rx*0.36*max(0.15,c0))
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(45,55,72,round(165*max(0.0,min(1.0,c0+0.1)))))
            p.drawRoundedRect(QtCore.QRectF(x0-kw/2,y0+h*0.08,kw,h*0.72),1.5,1.5)
        # Opposite specular highlight band
        c1=math.cos(self._shaft_angle+math.pi)
        if c1>0.0:
            x1=cx+rx*0.72*math.sin(self._shaft_angle+math.pi)
            sw=max(1.5,rx*0.24*c1)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(248,250,252,round(150*c1)))
            p.drawRoundedRect(QtCore.QRectF(x1-sw/2,y0+h*0.05,sw,h*0.86),1.0,1.0)

    def paint_power_flow(self,p,board):
        # Subtle PCB trace rails showing converter and VBUS paths on the board.
        for key,pts in pcb_trace_points.items():
            poly=QtGui.QPolygonF([QtCore.QPointF(board.x()+nx*board.width(),board.y()+ny*board.height()) for nx,ny in pts])
            p.setPen(QtGui.QPen(QtGui.QColor(226,232,240,65),max(1.2,board.width()*0.0014),QtCore.Qt.PenStyle.SolidLine,QtCore.Qt.PenCapStyle.RoundCap,QtCore.Qt.PenJoinStyle.RoundJoin))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush);p.drawPolyline(poly)
        spacing=44.0;step=4.0
        for key in ('cap','load','bat'):
            pw=self.branch_power[key];active=self.fresh and abs(pw)>=1.0
            samples,total=POWER_PATHS[key]
            dot_r=max(2.0,min(4.2,board.width()*(0.0022 if not active else 0.0024+0.0010*min(1.0,abs(pw)/220.0))))
            glow_r=dot_r*1.85
            fill=QtGui.QColor(250,204,21,245 if active else 75)
            halo=QtGui.QColor(245,158,11,70 if active else 0)
            s=self._dot_phase[key]%spacing
            while s<=total:
                idx=min(len(samples)-1,round(s/step))
                nx,ny=samples[idx]
                pt=QtCore.QPointF(board.x()+nx*board.width(),board.y()+ny*board.height())
                if active:
                    p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(halo);p.drawEllipse(pt,glow_r,glow_r)
                p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(fill);p.drawEllipse(pt,dot_r,dot_r)
                s+=spacing
        # Interactive hitbox on the PCB power stage explaining the Falstad power flow.
        stage=QtCore.QRectF(board.x()+0.025*board.width(),board.y()+0.075*board.height(),0.37*board.width(),0.32*board.height())
        bp=self.branch_power
        tip=(f"Power flow (yellow dots):\n"
             f"Load: {bp['load']:+.1f} W (Vbus × Iload)\n"
             f"Cap: {bp['cap']:+.1f} W (Vcap × Icap, + = charging)\n"
             f"Battery: {bp['bat']:+.1f} W ({bp['bat_mode']})")
        self.hitboxes.append((stage,'power',tip))

    def paint_leaders(self,p,board):
        for key,pts in self.LEADERS:
            c=instrument_color(self.states[key][0]);c.setAlpha(195)
            mapped=[QtCore.QPointF(board.x()+(px/3120)*board.width(),board.y()+(py/1400)*board.height()) for px,py in pts]
            p.setPen(QtGui.QPen(c,1.6,QtCore.Qt.PenStyle.SolidLine,QtCore.Qt.PenCapStyle.RoundCap,QtCore.Qt.PenJoinStyle.RoundJoin))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.drawPolyline(QtGui.QPolygonF(mapped))
            p.setPen(QtGui.QPen(QtGui.QColor('#eef6ff'),1.2));p.setBrush(instrument_color(self.states[key][0]))
            p.drawEllipse(mapped[0],4.5,4.5)

    def paint_dial(self,p,key,d,r,grouped=False):
        if not grouped:
            card=r.adjusted(2,2,-2,-2)
            p.setPen(QtGui.QPen(QtGui.QColor(30,41,59,180),1));p.setBrush(QtGui.QColor(15,24,38,200));p.drawRoundedRect(card,10,10)
        diameter=max(45,min(r.width()-18,r.height()-36))
        arc_top=r.y()+(r.height()-(diameter+24))/2
        arc=QtCore.QRectF(r.center().x()-diameter/2,arc_top,diameter,diameter)
        width=7;p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),width,QtCore.Qt.PenStyle.SolidLine,QtCore.Qt.PenCapStyle.RoundCap));p.drawArc(arc,225*16,-270*16)
        fraction=0 if d.value is None else max(0,min(1,(d.value-d.low)/(d.high-d.low)))
        if d.value is not None:
            p.setPen(QtGui.QPen(instrument_color(d.color),width,QtCore.Qt.PenStyle.SolidLine,QtCore.Qt.PenCapStyle.RoundCap));p.drawArc(arc,225*16,round(-270*fraction*16))
            angle=math.radians(225-270*fraction);center=arc.center()
            direction=QtCore.QPointF(math.cos(angle),-math.sin(angle))
            p.setPen(QtGui.QPen(QtGui.QColor(INK),2));p.drawLine(center+direction*(diameter*.36),center+direction*(diameter*.49))
        wide=r.width()>130
        self.text(p,QtCore.QRectF(r.x(),arc.y()+diameter*.25,r.width(),30),'—' if d.value is None else f'{d.value:.1f}' if d.unit=='V' else f'{d.value:+.0f}',22 if wide else 16,INK,True)
        self.text(p,QtCore.QRectF(r.x(),arc.y()+diameter*.54,r.width(),22),d.unit,13 if wide else 10.5,MUTED,True)
        self.text(p,QtCore.QRectF(r.x(),arc.bottom()-2,r.width(),22),d.title,12.5 if wide else 10,INK,True)
        self.hitboxes.append((r,key,self.states[key][1]+'\n'+self.states[key][2]+'\n'+d.detail+f'\nDial scale {d.low:g} to {d.high:g} {d.unit}. Capacitor/load/current use the energy bar’s existing sample average.'))

    def paint_light(self,p,key,r):
        name,value,color,tip=self.lights[key]
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),1));p.setBrush(QtGui.QColor(20,35,52,225));p.drawRoundedRect(r,9,9)
        compact=r.width()<145 or r.height()<52
        dot_x=r.x()+(14 if compact else 18);text_x=r.x()+(26 if compact else 34)
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(color));p.drawEllipse(QtCore.QPointF(dot_x,r.center().y()),5 if compact else 6,5 if compact else 6)
        title_size=9.0 if compact else 10;sub_size=7.5 if compact else 8.0
        half_h=r.height()/2
        title_rect=QtCore.QRectF(text_x,r.y()+4,max(10.0,r.right()-text_x-6),half_h-3)
        sub_rect=QtCore.QRectF(text_x,r.y()+half_h-1,max(10.0,r.right()-text_x-6),half_h-3)
        self.text(p,title_rect,name,title_size,INK,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        f=self.font();f.setPointSizeF(sub_size);f.setBold(False);p.setFont(f);p.setPen(instrument_color(color))
        elided=QtGui.QFontMetrics(f).elidedText(value,QtCore.Qt.TextElideMode.ElideRight,round(sub_rect.width()))
        p.drawText(sub_rect,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter,elided)
        self.hitboxes.append((r,key,tip))

    def paint_command_box(self,p,r):
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),1));p.setBrush(QtGui.QColor(20,35,52,225));p.drawRoundedRect(r,9,9)
        can_w=r.width()*0.36;uart_w=r.width()*0.34
        can_rect=QtCore.QRectF(r.x(),r.y(),can_w,r.height())
        uart_rect=QtCore.QRectF(r.x()+can_w,r.y(),uart_w,r.height())
        arb_rect=QtCore.QRectF(r.x()+can_w+uart_w,r.y(),r.width()-can_w-uart_w,r.height())
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),1))
        p.drawLine(QtCore.QPointF(uart_rect.x(),r.y()+8),QtCore.QPointF(uart_rect.x(),r.bottom()-8))
        p.drawLine(QtCore.QPointF(arb_rect.x(),r.y()+8),QtCore.QPointF(arb_rect.x(),r.bottom()-8))
        compact=r.height()<58
        f=self.font();f.setPointSizeF(7.5);f.setBold(False)
        # Left: CAN status
        cname,cval,ccol,ctip=self.lights['can']
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(ccol))
        p.drawEllipse(QtCore.QPointF(can_rect.x()+13,can_rect.center().y()),5,5)
        cw=max(24.0,can_rect.width()-28)
        self.text(p,QtCore.QRectF(can_rect.x()+24,can_rect.y()+4,cw,can_rect.height()/2-2),cname,9.5 if not compact else 8.5,INK,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        p.setFont(f);p.setPen(instrument_color(ccol))
        p.drawText(QtCore.QRectF(can_rect.x()+24,can_rect.y()+can_rect.height()/2-1,cw,can_rect.height()/2-3),QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter,QtGui.QFontMetrics(f).elidedText(cval,QtCore.Qt.TextElideMode.ElideRight,round(cw)))
        self.hitboxes.append((can_rect,'can',ctip+f'\nArbitrated: {self.source} ({self.arb_power} / {self.arb_energy})'))
        # Middle: UART status
        uname,uval,ucol,utip=self.lights['uart']
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(ucol))
        p.drawEllipse(QtCore.QPointF(uart_rect.x()+13,uart_rect.center().y()),5,5)
        uw=max(24.0,uart_rect.width()-28)
        self.text(p,QtCore.QRectF(uart_rect.x()+24,uart_rect.y()+4,uw,uart_rect.height()/2-2),uname,9.5 if not compact else 8.5,INK,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        p.setFont(f);p.setPen(instrument_color(ucol))
        p.drawText(QtCore.QRectF(uart_rect.x()+24,uart_rect.y()+uart_rect.height()/2-1,uw,uart_rect.height()/2-3),QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter,QtGui.QFontMetrics(f).elidedText(uval,QtCore.Qt.TextElideMode.ElideRight,round(uw)))
        self.hitboxes.append((uart_rect,'uart',utip))
        # Right: Final arbitrated W / J from SCV2
        aw=max(24.0,arb_rect.width()-16)
        self.text(p,QtCore.QRectF(arb_rect.x()+8,arb_rect.y()+4,aw,arb_rect.height()/2-2),self.arb_power,10.5 if not compact else 9.0,self.source_color if self.fresh else MUTED,True,QtCore.Qt.AlignmentFlag.AlignRight|QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.text(p,QtCore.QRectF(arb_rect.x()+8,arb_rect.y()+arb_rect.height()/2-1,aw,arb_rect.height()/2-3),self.arb_energy,9.5 if not compact else 8.5,INK if self.fresh else MUTED,True,QtCore.Qt.AlignmentFlag.AlignRight|QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.hitboxes.append((arb_rect,'source',f'Arbitrated input: {self.source}\nPower limit: {self.arb_power}\nBuffer energy: {self.arb_energy}'))

    def paint_footer(self,p):
        keys=('swen','pi','learn','burst','fault');gap=(self.width()-24)/len(keys)
        for i,key in enumerate(keys):
            name,value,color,tip=self.lights[key];r=QtCore.QRectF(12+i*gap,self.height()-34,gap-4,24)
            p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(color));p.drawEllipse(QtCore.QPointF(r.x()+8,r.center().y()),4,4)
            self.text(p,r.adjusted(18,0,0,0),name,8 if self.width()>600 else 6.5,color,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.hitboxes.append((r,key,tip))

    def show_detail(self,index,position):
        if self.hitboxes:
            _,key,tip=self.hitboxes[index%len(self.hitboxes)]
            QtWidgets.QToolTip.showText(position,key.upper()+'\n'+tip,self)

    def event(self,event):
        if event.type()==QtCore.QEvent.Type.ToolTip:
            for i,(r,_,_) in enumerate(self.hitboxes):
                if r.contains(event.pos()):self.show_detail(i,event.globalPos());return True
            QtWidgets.QToolTip.hideText();return True
        return super().event(event)

    def mousePressEvent(self,event):
        for i,(r,_,_) in enumerate(self.hitboxes):
            if r.contains(event.position()):self.focus_index=i;self.setFocus();self.show_detail(i,event.globalPosition().toPoint());self.update();return
        super().mousePressEvent(event)

    def keyPressEvent(self,event):
        if event.key() in (QtCore.Qt.Key.Key_Left,QtCore.Qt.Key.Key_Right):
            self.focus_index+=1 if event.key()==QtCore.Qt.Key.Key_Right else -1;self.update()
        elif event.key() in (QtCore.Qt.Key.Key_Return,QtCore.Qt.Key.Key_Enter,QtCore.Qt.Key.Key_Space) and self.hitboxes:
            r,_,_=self.hitboxes[self.focus_index%len(self.hitboxes)];self.show_detail(self.focus_index,self.mapToGlobal(r.center().toPoint()))
        else:super().keyPressEvent(event)
