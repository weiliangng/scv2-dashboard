"""Painted board instruments, driven by the existing energy-bar refresh only."""
from dataclasses import dataclass
import math

from PySide6 import QtCore, QtGui, QtWidgets
from setup_backend import resource
from setup_state import board_state, transport_states, source_text, GREY, GREEN, RED, AMBER, BLUE

INK='#e5edf6';MUTED='#91a3b8';TRACK='#283749';PANEL='#101c2b'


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
    # Top-view connector positions from the supplied render. CN1 = CSNOUT
    # (capacitor), CN2 = VBUSIN, U1 = VBUSOUT. Both U11/U12 share CAN nets.
    MARKERS=(('cap',.908,.095,'CAP'),('load',.945,.255,'LOAD'),('bus',.908,.442,'BUS'),
             ('uart',.912,.595,'UART'),('can',.91,.832,'CAN'),('can',.91,.935,'CAN'),
             ('usb',.76,.923,'USB'),('esp',.635,.941,'ESP RX'))

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(280);self.setMinimumHeight(460)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,QtWidgets.QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Live board gauges and status lights')
        self.pixmap=QtGui.QPixmap(str(resource('assets/board-top.png')))
        if self.pixmap.isNull():raise RuntimeError('Board HUD image is missing')
        self._scaled=QtGui.QPixmap();self._scale_key=None
        self.states={};self.dials={};self.lights={};self.source='NO DATA';self.source_color=GREY
        self.detail='Waiting for telemetry';self.hitboxes=[];self.focus_index=0;self.fresh=False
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
            short={'can':('P/E FRESH' if color==GREEN else 'PACKETS MISSING' if color==AMBER else 'UNPROVEN'),
                   'uart':('SELECTED' if color==GREEN else 'STANDBY' if color==GREY and fresh else 'NO SOURCE'),
                   'usb':('STREAMING' if color==GREEN else 'ENUMERATED' if color==AMBER and not context.get('serial_open') else 'STALE' if context.get('serial_open') else 'OFFLINE'),
                   'esp':('STREAMING' if color==GREEN else 'CHECK STREAM' if color==AMBER else 'UNPROVEN')}[key]
            if not fresh and key in ('can','uart'):short='UNKNOWN'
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
        self.setAccessibleDescription(self.detail+'; '+'; '.join(k+': '+x[1] for k,x in self.states.items()))

    def regions(self):
        w=self.width();h=self.height();pad=16;footer=42
        if w>=850:
            side=min(190,w*.175);right=min(200,w*.18)
            board=QtCore.QRectF(pad+side,42,w-side-right-2*pad,h-footer-54)
            dials=[QtCore.QRectF(pad,42+i*(h-footer-54)/3,side-10,(h-footer-54)/3) for i in range(3)]
            lamps=[QtCore.QRectF(w-right-pad,52+i*65,right,57) for i in range(4)]
        else:
            gauge_h=138
            dials=[QtCore.QRectF(pad+i*(w-2*pad)/3,42,(w-2*pad)/3,gauge_h) for i in range(3)]
            board=QtCore.QRectF(pad,42+gauge_h,w-2*pad,h-footer-gauge_h-200)
            lamps=[QtCore.QRectF(pad+(i%2)*(w-2*pad)/2,h-footer-148+(i//2)*68,(w-2*pad)/2-8,60) for i in range(4)]
        return board,dials,lamps

    def resizeEvent(self,event):
        super().resizeEvent(event)
        desired=460 if self.width()>=850 else 730 if self.width()>=600 else 760
        if self.minimumHeight()!=desired:self.setMinimumHeight(desired)

    def board_rect(self,space):
        size=self.pixmap.size().scaled(space.size().toSize(),QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        return QtCore.QRectF(space.center().x()-size.width()/2,space.center().y()-size.height()/2,size.width(),size.height())

    def text(self,p,rect,text,size=11,color=INK,bold=False,align=QtCore.Qt.AlignmentFlag.AlignCenter):
        f=self.font();f.setPointSizeF(size);f.setBold(bold);p.setFont(f);p.setPen(instrument_color(color));p.drawText(rect,align,text)

    def paintEvent(self,event):
        p=QtGui.QPainter(self);p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(QtGui.QColor(PANEL));p.drawRoundedRect(QtCore.QRectF(self.rect()),16,16)
        self.hitboxes=[]
        self.text(p,QtCore.QRectF(18,9,170,22),'SCV2  /  TOP VIEW',10,MUTED,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.text(p,QtCore.QRectF(self.width()-270,9,250,22),self.source+'   '+self.budget,10,self.source_color,True,QtCore.Qt.AlignmentFlag.AlignRight|QtCore.Qt.AlignmentFlag.AlignVCenter)
        space,dial_rects,lamps=self.regions();board=self.board_rect(space)
        key=(round(board.width()),round(board.height()),self.devicePixelRatioF())
        if self._scale_key!=key:
            self._scaled=self.pixmap.scaled(round(board.width()*key[2]),round(board.height()*key[2]),QtCore.Qt.AspectRatioMode.KeepAspectRatio,QtCore.Qt.TransformationMode.SmoothTransformation)
            self._scaled.setDevicePixelRatio(key[2]);self._scale_key=key
        p.drawPixmap(board.topLeft(),self._scaled)
        for key,x,y,caption in self.MARKERS:
            c=instrument_color(self.states[key][0]);point=QtCore.QPointF(board.x()+x*board.width(),board.y()+y*board.height())
            r=QtCore.QRectF(point.x()-9,point.y()-9,18,18)
            p.setPen(QtGui.QPen(QtGui.QColor('#eef6ff'),2));p.setBrush(c);p.drawEllipse(r)
            # A compact dark label sits inside the board, next to its connector.
            width=49 if key!='esp' else 58
            tag=QtCore.QRectF(point.x()-width-13,point.y()-9,width,18)
            p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(QtGui.QColor('#101c2b'));p.drawRoundedRect(tag,4,4)
            self.text(p,tag,caption,8,INK,True)
            self.hitboxes.append((r.adjusted(-6,-6,6,6).united(tag),key,self.states[key][1]+'\n'+self.states[key][2]))
        for (key,d),r in zip(self.dials.items(),dial_rects):self.paint_dial(p,key,d,r)
        for key,r in zip(('can','uart','usb','esp'),lamps):self.paint_light(p,key,r)
        self.paint_footer(p)
        if self.hasFocus() and self.hitboxes:
            r,_,_=self.hitboxes[self.focus_index%len(self.hitboxes)]
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush);p.setPen(QtGui.QPen(QtGui.QColor('#e2e8f0'),1,QtCore.Qt.PenStyle.DashLine));p.drawRoundedRect(r,4,4)

    def paint_dial(self,p,key,d,r):
        diameter=max(45,min(r.width()-18,r.height()-28));arc=QtCore.QRectF(r.center().x()-diameter/2,r.y()+5,diameter,diameter)
        width=7;p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),width,QtCore.Qt.PenStyle.SolidLine,QtCore.Qt.PenCapStyle.RoundCap));p.drawArc(arc,225*16,-270*16)
        fraction=0 if d.value is None else max(0,min(1,(d.value-d.low)/(d.high-d.low)))
        if d.value is not None:
            p.setPen(QtGui.QPen(instrument_color(d.color),width,QtCore.Qt.PenStyle.SolidLine,QtCore.Qt.PenCapStyle.RoundCap));p.drawArc(arc,225*16,round(-270*fraction*16))
            angle=math.radians(225-270*fraction);center=arc.center()
            direction=QtCore.QPointF(math.cos(angle),-math.sin(angle))
            p.setPen(QtGui.QPen(QtGui.QColor(INK),2));p.drawLine(center+direction*(diameter*.36),center+direction*(diameter*.49))
        self.text(p,QtCore.QRectF(r.x(),arc.y()+diameter*.30,r.width(),28),'—' if d.value is None else f'{d.value:.1f}' if d.unit=='V' else f'{d.value:+.0f}',20 if r.width()>130 else 16,INK,True)
        self.text(p,QtCore.QRectF(r.x(),arc.y()+diameter*.55,r.width(),18),d.unit,9,MUTED)
        self.text(p,QtCore.QRectF(r.x(),arc.bottom()-6,r.width(),18),d.title,9,INK,True)
        self.hitboxes.append((r,key,self.states[key][1]+'\n'+self.states[key][2]+'\n'+d.detail+f'\nDial scale {d.low:g} to {d.high:g} {d.unit}. Capacitor/load/current use the energy bar’s existing sample average.'))

    def paint_light(self,p,key,r):
        name,value,color,tip=self.lights[key]
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),1));p.setBrush(QtGui.QColor('#142334'));p.drawRoundedRect(r,9,9)
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(color));p.drawEllipse(QtCore.QPointF(r.x()+18,r.center().y()),6,6)
        textrect=QtCore.QRectF(r.x()+34,r.y()+6,r.width()-40,20)
        self.text(p,textrect,name,10,INK,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        textrect.translate(0,20);self.text(p,textrect,value,8,color,False,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.hitboxes.append((r,key,tip))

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
