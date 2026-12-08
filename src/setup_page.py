"""Guided bring-up UI; reuses the dashboard's single transport and calibration owner."""
import json
from pathlib import Path
import sys
import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets
from serial.tools import list_ports

import setup_backend as backend
from setup_state import CalibrationProgress, board_state, source_text, GREY, GREEN, AMBER, RED
from setup_wifi import interfaces, join_wifi, restore_wifi


def label(text=''):
    w=QtWidgets.QLabel(text);w.setWordWrap(True)
    w.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


class Job(QtCore.QThread):
    log=QtCore.Signal(str)
    result=QtCore.Signal(object)
    failed=QtCore.Signal(str)

    def __init__(self,fn,parent):
        super().__init__(parent);self.fn=fn;self.cancel=threading.Event()

    def run(self):
        try:self.result.emit(self.fn(self.cancel,self.log.emit))
        except Exception as exc:self.failed.emit(str(exc))


class BoardMap(QtWidgets.QWidget):
    """Labelled RM8708A underside, connector markers match the source photograph."""
    def __init__(self):
        super().__init__();self.setMinimumSize(350,280)
        pix=QtGui.QPixmap(str(backend.resource('assets/board-pinout.png')))
        self.pix=pix.copy(0,630,944,639)
        self.buttons={}
        self.locations={'cap':(.108,.13),'load':(.10,.285),'bus':(.10,.445),
                        'uart':(.10,.575),'can':(.105,.81),'usb':(.25,.95),'esp':(.64,.95)}
        for key in self.locations:
            b=QtWidgets.QPushButton('●',self);b.setFixedSize(30,30)
            b.setAccessibleName(key+' connector status');b.clicked.connect(lambda _,k=key:self.details(k))
            self.buttons[key]=b
        self.states={};self.confirmed=False

    def details(self,key):
        state=self.states.get(key,(GREY,'Unknown','Choose the matching board revision first.'))
        QtWidgets.QMessageBox.information(self,key.upper(),state[1]+'\n\n'+state[2])

    def set_states(self,states,confirmed):
        self.states=states;self.confirmed=confirmed
        for key,b in self.buttons.items():
            color,text,detail=states.get(key,(GREY,'Unknown',''))
            if not confirmed:color=GREY;text='Select the matching board revision';detail='Photograph is the labelled underside, not a front-side wiring guide.'
            b.setStyleSheet(f'QPushButton{{color:white;background:{color};border:2px solid white;border-radius:15px;font-size:18px;}} QPushButton:focus{{border:3px solid #38bdf8;}}')
            b.setToolTip(key.upper()+': '+text+'\n'+detail)

    def resizeEvent(self,event):
        super().resizeEvent(event);r=self.image_rect()
        for key,(x,y) in self.locations.items():self.buttons[key].move(round(r.x()+x*r.width()-15),round(r.y()+y*r.height()-15))

    def image_rect(self):
        size=self.pix.size().scaled(self.size(),QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        return QtCore.QRect((self.width()-size.width())//2,(self.height()-size.height())//2,size.width(),size.height())

    def paintEvent(self,event):
        p=QtGui.QPainter(self);p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(self.image_rect(),self.pix)


class SetupPage(QtWidgets.QWidget):
    def __init__(self,dashboard,calibration):
        super().__init__();self.dashboard=dashboard;self.calibration=calibration
        self.root=backend.data_root();self.bundle=backend.load_bundle()
        self.job=None;self.images={};self.inspected=None;self.transaction=None;self.last_transaction=None;self.programmed={};self.transactions=[]
        self.sample=None;self.sample_at=None;self.bridge=None;self.bridge_at=None
        self.progress=CalibrationProgress();self.wifi_state=None;self.pairing=None
        recovery=self.root/'wifi-recovery.json'
        if recovery.exists():
            try:self.wifi_state=json.loads(recovery.read_text())
            except (OSError,ValueError):pass
        outer=QtWidgets.QVBoxLayout(self);outer.setContentsMargins(12,12,12,8)
        title=label('Set up your SCV2');title.setStyleSheet('font-size:22px;font-weight:600');outer.addWidget(title)
        self.overview=label('Already programmed? Go straight to Connect. USB-only operation can skip the optional bridge.');outer.addWidget(self.overview)
        split=QtWidgets.QHBoxLayout();outer.addLayout(split,1)
        self.stages=QtWidgets.QListWidget();self.stages.setFixedWidth(170)
        self.stages.addItems(['1  Prepare','2  Program','3  Connect','4  Check board','5  Calibrate'])
        split.addWidget(self.stages);self.stack=QtWidgets.QStackedWidget();split.addWidget(self.stack,1)
        self.stage_bodies=[]
        for _ in range(5):
            scroll=QtWidgets.QScrollArea();scroll.setWidgetResizable(True)
            body=QtWidgets.QWidget();layout=QtWidgets.QVBoxLayout(body);layout.setSpacing(12)
            scroll.setWidget(body);self.stack.addWidget(scroll);self.stage_bodies.append(layout)
        self.build_prepare();self.build_program();self.build_connect();self.build_board();self.build_calibrate()
        self.stages.currentRowChanged.connect(self.change_stage);self.stages.setCurrentRow(0)
        footer=QtWidgets.QHBoxLayout();self.status=label('Ready. No hardware or network changes have been made.');footer.addWidget(self.status,1)
        self.cancel_button=QtWidgets.QPushButton('Cancel operation');self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_job);footer.addWidget(self.cancel_button)
        outer.addLayout(footer)
        self.log_toggle=QtWidgets.QToolButton();self.log_toggle.setText('Technical log');self.log_toggle.setCheckable(True);outer.addWidget(self.log_toggle)
        self.log=QtWidgets.QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(1500);self.log.setMaximumHeight(170);self.log.hide()
        self.log_toggle.toggled.connect(self.log.setVisible);outer.addWidget(self.log)
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(500)
        self.refresh()

    def button(self,layout,text,fn):
        b=QtWidgets.QPushButton(text);b.clicked.connect(fn);layout.addWidget(b);return b

    def build_prepare(self):
        v=self.stage_bodies[0]
        v.addWidget(label('Prepare tools and a matched firmware bundle before joining bridge Wi-Fi. No Git, IDE, PlatformIO or compiler is needed.'))
        self.bundle_label=label();v.addWidget(self.bundle_label)
        row=QtWidgets.QHBoxLayout();v.addLayout(row)
        self.button(row,'Download / verify paired firmware',self.cache)
        self.button(row,'Check for newer bundle',self.update_bundle)
        self.button(row,'Import bundle manifest…',self.import_bundle)
        tools=QtWidgets.QFormLayout();v.addLayout(tools)
        found=backend.discover_tools(self.root)
        try:found.update(json.loads((self.root/'tools.json').read_text()))
        except (OSError,ValueError):pass
        self.cube=QtWidgets.QLineEdit(found['cube']);self.esp=QtWidgets.QLineEdit(found['esptool'])
        for name,edit in [('CubeProgrammer CLI',self.cube),('esptool 4.11.0',self.esp)]:
            line=QtWidgets.QHBoxLayout();line.addWidget(edit)
            b=QtWidgets.QPushButton('Browse…');b.clicked.connect(lambda _,w=edit:self.browse_tool(w));line.addWidget(b);tools.addRow(name,line)
            edit.textChanged.connect(self.invalidate_inspection)
            edit.editingFinished.connect(self.save_tool_preferences)
        row=QtWidgets.QHBoxLayout();v.addLayout(row)
        self.button(row,'Check installed tools',self.check_tools)
        self.button(row,'Get CubeProgrammer / drivers',lambda:QtGui.QDesktopServices.openUrl(QtCore.QUrl('https://www.st.com/en/development-tools/stm32cubeprog.html')))
        self.button(row,'Install official esptool helper',self.install_esptool)
        self.tools_label=label('CubeProgrammer uses ST’s official installer and license flow. The optional esptool helper is a pinned official Windows archive (about 44 MB).');v.addWidget(self.tools_label)
        v.addWidget(label('Firmware is bus-off bench tested. Powered robot load, calibration accuracy and radio range still need validation. Hash checks detect corruption; only use manifests you trust.'))
        v.addStretch()

    def build_program(self):
        v=self.stage_bodies[1]
        v.addWidget(label('Keep the DC bus off. Programming and inspection can reset the MCU. Disconnect the dashboard transport with the shared control above before continuing.'))
        form=QtWidgets.QFormLayout();v.addLayout(form)
        self.target=QtWidgets.QComboBox();self.target.addItem('SCV2 — STM32G431, 128 KiB','stm32');self.target.addItem('Optional ESP32-WROOM — 4 MiB','esp32');form.addRow('Target',self.target)
        self.probe=QtWidgets.QLineEdit();self.probe.setPlaceholderText('Automatic only when exactly one ST-LINK is present');form.addRow('ST-LINK serial',self.probe)
        self.esp_port=QtWidgets.QComboBox();self.esp_port.setEditable(True)
        self.esp_port.addItems([p.device for p in list_ports.comports()]);form.addRow('ESP USB port',self.esp_port)
        self.target.currentIndexChanged.connect(self.invalidate_inspection);self.probe.textChanged.connect(self.invalidate_inspection);self.esp_port.currentTextChanged.connect(self.invalidate_inspection)
        self.bus_off=QtWidgets.QCheckBox('I confirm the DC bus is OFF; USB / ST-LINK power remains connected.');v.addWidget(self.bus_off)
        self.nvs=QtWidgets.QCheckBox('ESP full-image programming replaces its NVS / saved Wi-Fi settings.');v.addWidget(self.nvs)
        row=QtWidgets.QHBoxLayout();v.addLayout(row)
        self.inspect_button=self.button(row,'Inspect target and back up',self.inspect_target)
        self.program_button=self.button(row,'Program and verify inspected target',self.program_target)
        self.program_details=label('Inspect first. SCV2 preserves crash/calibration pages 58–63, verifies the application, and changes only nSWBOOT0 / nBOOT0 / nBOOT1 as needed. No mass erase or ESP eFuse writes.');v.addWidget(self.program_details)
        self.boot_label=label('Application boot has not yet been verified.');v.addWidget(self.boot_label);v.addStretch()

    def build_connect(self):
        v=self.stage_bodies[2]
        v.addWidget(label('Use the single Source / Port / Connect toolbar above. Choose USB serial for wired bring-up, or Wi-Fi TCP at 192.168.4.1:8881 after joining the bridge AP. Connecting automatically records full raw telemetry.'))
        self.connection_label=label();v.addWidget(self.connection_label)
        form=QtWidgets.QFormLayout();v.addLayout(form)
        self.adapter=QtWidgets.QComboBox();self.adapter.setEditable(True);self.adapter.addItem('Wi-Fi');form.addRow('Windows Wi-Fi adapter',self.adapter)
        self.ssid=QtWidgets.QLineEdit();self.ssid.setPlaceholderText('SCV2-Bridge-XXXXXX — read the ESP AP name');form.addRow('Bridge SSID',self.ssid)
        self.password=QtWidgets.QLineEdit('33013401');self.password.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password);form.addRow('Debugger password',self.password)
        row=QtWidgets.QHBoxLayout();v.addLayout(row)
        self.button(row,'List Wi-Fi adapters',self.list_wifi)
        self.button(row,'Connect to bridge Wi-Fi…',self.join_wifi)
        self.restore_button=self.button(row,'Restore previous Wi-Fi',self.restore_wifi)
        self.button(row,'Windows Wi-Fi settings',lambda:QtGui.QDesktopServices.openUrl(QtCore.QUrl('ms-settings:network-wifi')))
        v.addWidget(label('Wi-Fi switching is optional and asks before changing your current connection. Internet may pause; download firmware first. If Windows denies access, allow location access or connect manually. A listed secondary adapter may be managed by the primary radio.'))
        row=QtWidgets.QHBoxLayout();v.addLayout(row)
        self.button(row,'Check bridge status',self.check_bridge)
        self.button(row,'Pair bridge with observed STM32…',self.pair_bridge)
        self.bridge_label=label('Bridge not checked. A working ESP AP does not prove the STM32 UART is connected.');v.addWidget(self.bridge_label);v.addStretch()

    def build_board(self):
        v=self.stage_bodies[3]
        self.revision=QtWidgets.QComboBox();self.revision.addItems(['Choose board revision for physical hotspots','RM8708A — labelled underside, view from back']);v.addWidget(self.revision)
        self.source_label=label();self.source_label.setStyleSheet('font-size:16px;font-weight:600');v.addWidget(self.source_label)
        row=QtWidgets.QHBoxLayout();v.addLayout(row,1);self.map=BoardMap();row.addWidget(self.map,1)
        cards=QtWidgets.QVBoxLayout();row.addLayout(cards,1);self.port_labels={}
        for key,title in [('cap','Capacitor XT30'),('bus','Bus XT30'),('load','Load XT30'),('can','CAN'),('uart','External command UART'),('usb','STM32 USB'),('esp','ESP debug UART / Wi-Fi')]:
            w=label(title+' — unknown');w.setMinimumHeight(44);cards.addWidget(w);self.port_labels[key]=(title,w)
        v.addWidget(label('Hover or click a marker; keyboard Tab + Enter also opens details. Voltages/currents describe measured conditions, not polarity or mechanical insertion. Grey means unknown/stale. Debug UART on the connector labelled I2C is distinct from the command UART.'))

    def build_calibrate(self):
        v=self.stage_bodies[4]
        v.addWidget(label('Drive repeated acceleration, stop and reversal once the board is safely installed. Both charge and discharge need varied current. Idle, stale feedback and rail-limited periods do not count as successful calibration.'))
        self.progress_label=label();v.addWidget(self.progress_label)
        self.validation=QtWidgets.QCheckBox('A separate run with different load patterns has been reviewed.');v.addWidget(self.validation)
        self.button(v,'Export bring-up report + raw telemetry…',self.export_report)
        v.addWidget(self.calibration,1)

    def change_stage(self,index):
        self.stack.setCurrentIndex(index)
        if hasattr(self.dashboard,'plot_controls'):
            self.dashboard.plot_controls.setVisible(index==4 and self.dashboard.tabs.currentWidget() is self)

    def browse_tool(self,edit):
        path,_=QtWidgets.QFileDialog.getOpenFileName(self,'Select programmer executable',str(Path(edit.text()).parent),'Tools (*.exe *.py);;All files (*)')
        if path:edit.setText(path);self.save_tool_preferences()

    def save_tool_preferences(self):
        try:backend.write_report(self.root,'tools.json',{'cube':self.cube.text(),'esptool':self.esp.text()})
        except OSError as exc:self.job_failed(str(exc))

    def refresh_esp_ports(self):
        old=self.esp_port.currentText();self.esp_port.blockSignals(True)
        self.esp_port.clear();self.esp_port.addItems([p.device for p in list_ports.comports()])
        if old:self.esp_port.setCurrentText(old)
        self.esp_port.blockSignals(False)

    def invalidate_inspection(self,*_):
        self.inspected=None
        if hasattr(self,'program_button'):self.program_button.setEnabled(False)

    def start(self,title,fn,done=lambda _:None):
        if self.job is not None:return
        self.status.setText(title+'…');self.status.setStyleSheet('color:#334155;')
        self.log.appendPlainText('\n'+title)
        self.job=Job(fn,self);self.job.log.connect(self.log.appendPlainText)
        self.job_title=title
        self.job.result.connect(done);self.job.failed.connect(self.job_failed)
        self.job.finished.connect(self.job_finished);self.cancel_button.setEnabled(True)
        self.stack.setEnabled(False);self.dashboard.tabs.tabBar().setEnabled(False)
        self.dashboard.connect_button.setEnabled(False);self.dashboard.update_transport_controls();self.job.start()

    def job_failed(self,error):
        self.status.setText(error);self.status.setStyleSheet('color:#b91c1c;');self.log.appendPlainText('FAILED: '+error)
        if self.transaction:
            try:backend.write_report(self.transaction,'failure.json',{'error':error})
            except OSError:self.log.appendPlainText('Could not save failure report; export the technical log.')

    def job_finished(self):
        if self.transaction:
            try:(Path(self.transaction)/'transcript.txt').write_text(self.log.toPlainText(),encoding='utf-8')
            except OSError:pass
        self.stack.setEnabled(True);self.cancel_button.setEnabled(False)
        self.job.deleteLater();self.job=None;self.refresh()
        self.dashboard.tabs.tabBar().setEnabled(True);self.dashboard.connect_button.setEnabled(True)
        self.dashboard.update_transport_controls()
        if self.status.text()==self.job_title+'…':self.status.setText(self.job_title+' complete. Review the result above.')

    def cancel_job(self):
        if self.job:
            if QtWidgets.QMessageBox.question(self,'Cancel operation?','Cancellation during programming can leave an incomplete image. Keep the DC bus off and retry if necessary.')==QtWidgets.QMessageBox.StandardButton.Yes:
                self.job.cancel.set();self.cancel_button.setEnabled(False)

    def cache(self):
        m=self.bundle
        self.start('Prepare firmware',lambda cancel,log:backend.cache_bundle(m,self.root,cancel,log),self.cached)

    def cached(self,paths):self.images=paths;self.status.setText('Both firmware images are verified and cached for offline use.')

    def update_bundle(self):
        if self.dashboard.reader is not None:
            QtWidgets.QMessageBox.information(self,'Disconnect first','Disconnect telemetry before selecting another firmware bundle.');return
        self.start('Check published bundle',lambda c,l:backend.fetch_bundle(self.root),self.select_bundle)

    def select_bundle(self,m):
        # No board writes occur here. Any unknown installed build is explicitly reviewed during Program.
        self.bundle=m;self.images={};self.invalidate_inspection();self.status.setText('Selected '+m['bundle_id']+'. Download / verify before programming.');self.refresh()

    def import_bundle(self):
        path,_=QtWidgets.QFileDialog.getOpenFileName(self,'Import trusted compatible bundle manifest','','JSON (*.json)')
        if path:
            try:self.select_bundle(backend.load_bundle(path));self.status.setText('Imported manifest — review provenance; no firmware has been programmed.')
            except (OSError,ValueError,KeyError) as exc:self.job_failed(str(exc))

    def check_tools(self):
        cube=self.cube.text();esp=self.esp.text()
        def work(c,l):
            run=backend.Runner(l,c);result={}
            for key,path,args in [('cube',cube,['--version']),('esptool',esp,['version'])]:
                if not path:result[key]='Not installed';continue
                try:
                    text=run(backend.tool_command(path)+args,timeout=15)
                    if key=='esptool' and '4.11.0' not in text:raise ValueError('This flow requires esptool 4.11.0')
                    result[key]=text.strip()[:250]
                except (OSError,ValueError,RuntimeError) as e:result[key]=str(e)
            return result
        self.start('Check programmer tools',work,lambda r:self.tools_label.setText('\n'.join(k+': '+v for k,v in r.items())))

    def install_esptool(self):
        def done(path):
            self.esp.setText(path);self.save_tool_preferences();self.status.setText('Official esptool 4.11.0 installed and version checked.')
        self.start('Install official esptool 4.11.0',lambda c,l:backend.provision_esptool(self.root,c,l),done)

    def safe_to_program(self):
        if self.dashboard.reader is not None or self.dashboard.lab.worker is not None or self.dashboard.lab.playing or self.dashboard.board_calibration.busy:
            QtWidgets.QMessageBox.warning(self,'Disconnect first','Stop simulation/playback and disconnect telemetry before inspecting/programming.');return False
        if not self.bus_off.isChecked():
            QtWidgets.QMessageBox.warning(self,'DC bus confirmation','Confirm the DC bus is OFF immediately before this operation.');return False
        return True

    def inspect_target(self):
        if not self.safe_to_program():return
        target=self.target.currentData();cube=self.cube.text();esp=self.esp.text();port=self.esp_port.currentText().strip();probe=self.probe.text().strip() or None
        folder=backend.new_transaction(self.root);self.transaction=folder;self.transactions.append(folder);self.invalidate_inspection()
        def work(c,l):
            run=backend.Runner(l,c)
            if target=='esp32':
                text=run(backend.tool_command(esp)+['version'])
                if '4.11.0' not in text:raise ValueError('Use esptool 4.11.0')
                identity=backend.inspect_esp(esp,port,run)
            else:identity=backend.inspect_stm(cube,folder,run,probe)
            backend.write_report(folder,'inspection.json',{'target':target,'identity':identity,'bundle':self.bundle['bundle_id']})
            return {'target':target,'identity':identity,'folder':str(folder),'port':port}
        self.start('Inspect and back up target',work,self.inspection_done)
        self.bus_off.setChecked(False)

    def inspection_done(self,result):
        self.inspected=result;identity=result['identity']
        expected=self.bundle['devices'][result['target']]['profile']
        differences={k:[identity['options'][k],v] for k,v in expected.get('option_bytes',{}).items() if identity['options'][k]!=v}
        self.program_details.setText('Inspected '+json.dumps(identity)+'. Option-byte differences (old → new): '+json.dumps(differences)+'. Backup/report: '+result['folder'])
        self.status.setText('Inspection complete. Review the target and confirm DC bus off again before programming.')

    def program_target(self):
        if not self.safe_to_program() or not self.inspected:return
        target=self.target.currentData();info=dict(self.inspected);m=self.bundle
        if target not in self.images:
            QtWidgets.QMessageBox.warning(self,'Firmware not cached','Prepare → Download / verify paired firmware first.');return
        if target=='esp32' and not self.nvs.isChecked():
            QtWidgets.QMessageBox.warning(self,'ESP NVS replacement','A complete ESP image replaces NVS. Confirm that action first.');return
        expected=m['devices'][target]['firmware'];image=self.images[target]
        observed=self.calibration.diagnostics
        old=observed['build_tag'] if observed and target=='stm32' else 'not verified'
        message=f"Program {target} {info['identity']} with bundle {m['bundle_id']}?\n\nPreviously observed STM32 build: {old}\nSelected build: {expected.get('d1_build_tag',expected.get('source_id'))}\n\nBuilds are not ordered versions. Review the selected bundle to avoid an unintended downgrade. Keep DC bus OFF."
        if QtWidgets.QMessageBox.question(self,'Program inspected target',message)!=QtWidgets.QMessageBox.StandardButton.Yes:return
        cube=self.cube.text();esp=self.esp.text()
        def work(c,l):
            run=backend.Runner(l,c)
            if target=='stm32':result=backend.program_stm(cube,image,m,info['identity'],info['folder'],run)
            else:result=backend.program_esp(esp,info['port'],image,m,info['identity'],run)
            backend.write_report(info['folder'],'programming.json',result|{'bundle':m,'dc_bus_off_confirmed':True})
            return result|{'target':target}
        self.start('Program and verify',work,self.program_done);self.bus_off.setChecked(False)

    def program_done(self,result):
        self.programmed[result['target']]=result
        self.last_transaction=result;self.invalidate_inspection()
        self.status.setText(result['next']);self.program_details.setText('Flash verification passed. '+result['next'])

    def list_wifi(self):
        def done(all_adapters):
            self.adapter.clear();self.adapter.addItems(all_adapters)
            self.status.setText('; '.join(n+': '+v.get('SSID',v['State']) for n,v in all_adapters.items()))
        self.start('Read Windows Wi-Fi adapters',lambda c,l:interfaces(backend.Runner(l,c)),done)

    def join_wifi(self):
        if self.wifi_state:
            QtWidgets.QMessageBox.information(self,'Pending Wi-Fi restoration','Restore the previous session first.');return
        if len(self.images)!=2:
            QtWidgets.QMessageBox.information(self,'Prepare for offline use','Download / verify firmware first, before leaving Internet Wi-Fi.');return
        if self.dashboard.reader is not None:
            QtWidgets.QMessageBox.information(self,'Disconnect telemetry','Disconnect the current transport before switching Wi-Fi.');return
        interface=self.adapter.currentText();ssid=self.ssid.text().strip();password=self.password.text()
        if QtWidgets.QMessageBox.question(self,'Switch this PC’s Wi-Fi?',f'Switch adapter {interface} to {ssid}?\nYour current profile will be saved for restoration. Internet may pause. Use Restore previous Wi-Fi when finished.')!=QtWidgets.QMessageBox.StandardButton.Yes:return
        self.start('Join bridge Wi-Fi',lambda c,l:join_wifi(interface,ssid,password,self.root,c,l),self.wifi_joined)

    def wifi_joined(self,state):self.wifi_state=state;self.status.setText('Associated with '+state['target_ssid']+'. Check bridge status, then connect the shared toolbar using Wi-Fi TCP.')

    def restore_wifi(self):
        state=self.wifi_state
        if not state:
            p=self.root/'wifi-recovery.json'
            if p.exists():state=json.loads(p.read_text())
        if not state:return
        if self.dashboard.reader is not None:
            QtWidgets.QMessageBox.information(self,'Disconnect telemetry','Disconnect the current transport before restoring Wi-Fi.');return
        def done(text):self.wifi_state=None;self.status.setText(text)
        self.start('Restore previous Wi-Fi',lambda c,l:restore_wifi(state,l),done)

    def check_bridge(self):
        host=self.dashboard.tcp_host.text().strip()
        def done(status):
            self.bridge=status;self.bridge_at=time.monotonic();self.status.setText('Bridge responded. STM32 stream freshness is checked separately.');self.refresh()
        self.start('Read bridge status',lambda c,l:backend.bridge_status(host),done)

    def pair_bridge(self):
        d=self.calibration.diagnostics
        d_at=self.calibration.diagnostics_at
        same_bridge=bool(self.bridge and self.bridge.get('boot_id')==self.dashboard.wireless_timeline.boot_id
                         and self.bridge.get('source_id')==self.bundle['devices']['esp32']['firmware']['source_id']
                         and self.bridge.get('read_only') is True)
        if not same_bridge or self.bridge_at is None or time.monotonic()-self.bridge_at>10 or not d or d_at is None or time.monotonic()-d_at>3 or not self.is_fresh() or self.dashboard.transport_combo.currentData()!='tcp':
            QtWidgets.QMessageBox.information(self,'Need fresh wireless identities','Check bridge status and receive fresh STM32 T2/D1 over that bridge TCP first.');return
        identity=self.bridge.get('device_id');uid=d['uid']
        if QtWidgets.QMessageBox.question(self,'Record device pairing?',f'Pair bridge {identity} with STM32 {uid}?\nReview the identities if hardware was swapped.')!=QtWidgets.QMessageBox.StandardButton.Yes:return
        path=self.root/'pairings.json'
        try:pairings=json.loads(path.read_text()) if path.exists() else {}
        except (ValueError,OSError):pairings={}
        pairings[identity]=uid;backend.write_report(self.root,'pairings.json',pairings);self.pairing=(identity,uid);self.status.setText('Explicit pairing saved locally.')

    def clear_session(self):
        self.sample=None;self.sample_at=None;self.progress.reset();self.bridge=None;self.bridge_at=None;self.validation.setChecked(False)

    def set_diagnostics(self,d,at):
        self.progress.identity(d['uid'])

    def observe_sample(self,s,received_at):
        self.sample=s;self.sample_at=received_at
        d=self.calibration.diagnostics;at=self.calibration.diagnostics_at
        self.progress.observe(s,d,time.monotonic()-at if at is not None else 99)

    def is_fresh(self):
        return (self.sample_at is not None and time.monotonic()-self.sample_at<2
                and (not self.dashboard.using_tcp() or self.dashboard.wireless_timeline.queue_age_ms<1500))

    def refresh(self):
        fresh=self.is_fresh();s=self.sample;d=self.calibration.diagnostics
        d_fresh=bool(d and self.calibration.diagnostics_at is not None and time.monotonic()-self.calibration.diagnostics_at<3)
        stm=self.bundle['devices']['stm32']['firmware'];esp=self.bundle['devices']['esp32']['firmware']
        self.bundle_label.setText(f"Bundle {self.bundle['bundle_id']} · STM32 {stm['d1_build_tag']} · ESP {esp['source_id']}\n{self.bundle['status']} · verified cache: {'ready' if len(self.images)==2 else 'not prepared'}")
        self.inspect_button.setEnabled(self.job is None)
        self.program_button.setEnabled(self.job is None and bool(self.inspected))
        pending=self.wifi_state is not None or (self.root/'wifi-recovery.json').exists()
        self.restore_button.setEnabled(pending)
        source=source_text(s,fresh);self.source_label.setText(source)
        states=board_state(s,fresh)
        enumerated=[p.device for p in list_ports.comports() if getattr(p,'vid',None)==0x0483 and getattr(p,'pid',None)==0x5740]
        usb_open=self.dashboard.serial_connected
        states['usb']=(GREEN if usb_open and fresh else AMBER if enumerated else GREY,
                       'COM open + fresh telemetry' if usb_open and fresh else 'Enumerated: '+', '.join(enumerated) if enumerated else 'Not enumerated',
                       'USB enumeration, this app owning COM, and fresh STM32 data are separate checks.')
        bridge_fresh=self.bridge_at is not None and time.monotonic()-self.bridge_at<10
        wireless=self.dashboard.using_tcp() and self.dashboard.tcp_link_up and fresh
        states['esp']=(GREEN if wireless and bridge_fresh else AMBER if bridge_fresh or wireless else GREY,
                       'Bridge + fresh STM32 stream' if wireless and bridge_fresh else 'STM32 stream; check bridge identity' if wireless else 'Bridge responds; STM32 stream unproven' if bridge_fresh else 'Bridge status not checked / stale',
                       'One-way debug UART. ESP Wi-Fi alive is separate from STM32 boot/telemetry. HTTP status is a point-in-time check.')
        self.map.set_states(states,self.revision.currentIndex()==1)
        for key,(title,w) in self.port_labels.items():
            color,text,detail=states[key];w.setText(title+'\n'+text);w.setStyleSheet(f'color:{color};border-left:4px solid {color};padding:4px 8px;');w.setToolTip(detail)
        self.connection_label.setText(source+'\n'+('Fresh telemetry; raw ingress recording is active.' if fresh and self.dashboard.lab.recorder.active else 'Waiting for fresh telemetry. Use the shared Connect control above.'))
        match=bool(fresh and d_fresh and d['build_tag']==stm['d1_build_tag'])
        known_uid=self.programmed.get('stm32',{}).get('identity',{}).get('uid')
        safe=bool(s and s['uvlo'] and not s['swen_out'] and not s['fault_latched'])
        same=not known_uid or bool(d and d['uid']==known_uid)
        self.boot_assessment={'stm32_build_match':match,'inspected_uid_match':same if known_uid else None,
            'safe_startup_now':safe,'stm32_passed_now':bool(match and safe and same),
            'bridge_identity_current':bool(bridge_fresh and self.bridge and self.bridge.get('source_id')==esp['source_id'] and self.bridge.get('read_only') is True)}
        self.boot_label.setText('Boot verified: expected STM32 build, fresh T2/D1, UVLO and SWEN off'+(' with inspected UID.' if known_uid else ' (no programmer identity in this session).') if match and safe and same else 'Boot verification pending: need fresh matching D1/T2, inspected UID if available, UVLO, SWEN off and no latched fault.')
        self.progress_label.setText(self.progress.summary(s,d if d_fresh else None,fresh))
        if self.bridge:
            b=self.bridge;ok=b.get('source_id')==esp['source_id'] and b.get('read_only') is True
            pairing=''
            p=self.root/'pairings.json'
            try:saved=json.loads(p.read_text()) if p.exists() else {}
            except (OSError,ValueError):saved={}
            if b.get('device_id') in saved and d and saved[b['device_id']]!=d['uid']:pairing=' · PAIRING MISMATCH: hardware swapped'
            self.bridge_label.setText(f"Bridge {b.get('device_id')} · build {b.get('source_id')} · {'expected / read-only' if ok else 'UNEXPECTED identity or mode'} · {'HTTP check current' if bridge_fresh else 'HTTP check stale'}\nUART age {b.get('uart_age_ms')} ms · STM32 record age {b.get('telemetry_age_ms')} ms · drops {b.get('drops')}{pairing}")

    def export_report(self):
        directory=QtWidgets.QFileDialog.getExistingDirectory(self,'Choose report parent directory')
        if not directory:return
        out=backend.new_transaction(directory)
        sample=dict(self.sample) if self.sample else None
        diag=dict(self.calibration.diagnostics) if self.calibration.diagnostics else None
        report={'schema':1,'bundle':self.bundle,'telemetry':sample,'telemetry_fresh_at_export':self.is_fresh(),
                'diagnostics':diag,'bridge_status':self.bridge,'stability':self.progress.summary(sample,diag,self.is_fresh()),
                'boot_assessment':self.boot_assessment,
                'observed_updates':{k:list(v) for k,v in self.progress.points.items()},
                'independent_run_reviewed_by_user':self.validation.isChecked(),'programming':self.programmed,
                'inspection':self.inspected,'raw_records':'T2/D1 snapshots only; original accepted-window regressors are not emitted by this firmware.'}
        recorder=self.dashboard.lab.recorder;transactions=list(self.transactions);log_text=self.log.toPlainText()
        if any(out.resolve().is_relative_to(Path(t).resolve()) for t in transactions):
            QtWidgets.QMessageBox.warning(self,'Choose another directory','A report cannot be exported inside a programmer backup that it would copy.');return
        def work(c,l):
            backend.write_report(out,'bringup.json',report)
            (out/'technical-log.txt').write_text(log_text,encoding='utf-8')
            if hasattr(recorder,'path'):recorder.snapshot(out/'raw_session')
            for transaction in transactions:
                if Path(transaction).exists():
                    import shutil
                    shutil.copytree(transaction,out/'programmer'/Path(transaction).name)
            return str(out)
        self.start('Export report and raw telemetry',work,lambda p:self.status.setText('Saved '+p))

    def can_close(self):
        if self.job is not None:
            self.status.setText('Wait for this operation to finish, or cancel it, before closing.');return False
        if self.wifi_state or (self.root/'wifi-recovery.json').exists():
            self.stages.setCurrentRow(2);self.dashboard.tabs.setCurrentWidget(self)
            box=QtWidgets.QMessageBox(self);box.setWindowTitle('Restore previous Wi-Fi?')
            box.setText('A bridge Wi-Fi session has a saved restoration record. Restore it from Connect, or leave this network in place and keep the recovery record for next launch.')
            restore=box.addButton('Return to Connect',QtWidgets.QMessageBox.ButtonRole.RejectRole)
            leave=box.addButton('Keep Wi-Fi and close',QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(restore);box.exec()
            return box.clickedButton() is leave
        return True
