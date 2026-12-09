"""Painted board instruments, driven by the existing energy-bar refresh only."""
from dataclasses import dataclass
import math

from PySide6 import QtCore, QtGui, QtWidgets
from setup_backend import resource
from setup_state import board_state, transport_states, source_text, GREY, GREEN, RED, AMBER, BLUE

INK='#e5edf6';MUTED='#91a3b8';TRACK='#283749';PANEL='#111722'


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
        self.budget='— W';self.can_energy='— J';self.uart_metrics=''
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
        if fresh and s:
            if s.get('can_e_disabled'):self.can_energy='E OFF'
            elif s.get('can_e_valid') and s.get('can_e_fresh'):self.can_energy=f"{s['can_e']} J"
            else:self.can_energy='— J'
            if all(s.get(k) for k in ('uart_p_valid','uart_p_fresh','uart_e_valid','uart_e_fresh')):
                self.uart_metrics=f"{s['uart_p']} W · {s['uart_e']} J"
            else:self.uart_metrics=''
        else:
            self.can_energy='— J';self.uart_metrics=''
        self.setAccessibleDescription(self.detail+'; '+'; '.join(k+': '+x[1] for k,x in self.states.items()))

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
        for (key,d),r in zip(self.dials.items(),dial_rects):self.paint_dial(p,key,d,r,bool(groups))
        for key in ('esp','usb'):self.paint_light(p,key,boxes[key])
        self.paint_command_box(p,boxes['command'])
        self.paint_footer(p)
        if self.hasFocus() and self.hitboxes:
            r,_,_=self.hitboxes[self.focus_index%len(self.hitboxes)]
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush);p.setPen(QtGui.QPen(QtGui.QColor('#e2e8f0'),1,QtCore.Qt.PenStyle.DashLine));p.drawRoundedRect(r,4,4)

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
        diameter=max(45,min(r.width()-18,r.height()-34))
        arc_top=r.y()+(r.height()-(diameter+22))/2
        arc=QtCore.QRectF(r.center().x()-diameter/2,arc_top,diameter,diameter)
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
        self.text(p,QtCore.QRectF(r.x(),arc.bottom()-2,r.width(),18),d.title,9,INK,True)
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
        can_w=r.width()*0.60
        can_rect=QtCore.QRectF(r.x(),r.y(),can_w,r.height())
        uart_rect=QtCore.QRectF(r.x()+can_w,r.y(),r.width()-can_w,r.height())
        p.setPen(QtGui.QPen(QtGui.QColor(TRACK),1));p.drawLine(QtCore.QPointF(uart_rect.x(),r.y()+8),QtCore.QPointF(uart_rect.x(),r.bottom()-8))
        compact=r.height()<58
        # Left half: CAN status + budget power & energy
        cname,cval,ccol,ctip=self.lights['can']
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(ccol))
        p.drawEllipse(QtCore.QPointF(can_rect.x()+14,can_rect.center().y()),5,5)
        left_w=max(64.0,can_rect.width()*0.62)
        self.text(p,QtCore.QRectF(can_rect.x()+26,can_rect.y()+4,left_w,can_rect.height()/2-2),cname,9.5 if not compact else 8.5,INK,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        f=self.font();f.setPointSizeF(7.5);f.setBold(False);p.setFont(f);p.setPen(instrument_color(ccol))
        elided=QtGui.QFontMetrics(f).elidedText(cval,QtCore.Qt.TextElideMode.ElideRight,round(left_w))
        p.drawText(QtCore.QRectF(can_rect.x()+26,can_rect.y()+can_rect.height()/2-1,left_w,can_rect.height()/2-3),QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter,elided)
        # CAN Power & Energy on the right side of the CAN section
        metric_x=can_rect.x()+26+left_w;metric_w=max(32.0,can_rect.right()-metric_x-8)
        self.text(p,QtCore.QRectF(metric_x,can_rect.y()+4,metric_w,can_rect.height()/2-2),self.budget,9.5 if not compact else 8.5,self.source_color if self.fresh else MUTED,True,QtCore.Qt.AlignmentFlag.AlignRight|QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.text(p,QtCore.QRectF(metric_x,can_rect.y()+can_rect.height()/2-1,metric_w,can_rect.height()/2-3),self.can_energy,8.5 if not compact else 7.5,INK if self.fresh else MUTED,True,QtCore.Qt.AlignmentFlag.AlignRight|QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.hitboxes.append((can_rect,'can',ctip+f'\nActive source: {self.source} ({self.budget} / {self.can_energy})'))
        # Right half: UART status
        uname,uval,ucol,utip=self.lights['uart']
        p.setPen(QtCore.Qt.PenStyle.NoPen);p.setBrush(instrument_color(ucol))
        p.drawEllipse(QtCore.QPointF(uart_rect.x()+14,uart_rect.center().y()),5,5)
        utext_w=max(20.0,uart_rect.width()-32)
        self.text(p,QtCore.QRectF(uart_rect.x()+26,uart_rect.y()+4,utext_w,uart_rect.height()/2-2),uname,9.5 if not compact else 8.5,INK,True,QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter)
        if self.uart_metrics:
            self.text(p,QtCore.QRectF(uart_rect.x()+26,uart_rect.y()+4,utext_w,uart_rect.height()/2-2),self.uart_metrics,8.0,INK,True,QtCore.Qt.AlignmentFlag.AlignRight|QtCore.Qt.AlignmentFlag.AlignVCenter)
        p.setFont(f);p.setPen(instrument_color(ucol))
        elided_u=QtGui.QFontMetrics(f).elidedText(uval,QtCore.Qt.TextElideMode.ElideRight,round(utext_w))
        p.drawText(QtCore.QRectF(uart_rect.x()+26,uart_rect.y()+uart_rect.height()/2-1,utext_w,uart_rect.height()/2-3),QtCore.Qt.AlignmentFlag.AlignLeft|QtCore.Qt.AlignmentFlag.AlignVCenter,elided_u)
        self.hitboxes.append((uart_rect,'uart',utip))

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
