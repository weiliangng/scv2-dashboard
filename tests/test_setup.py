import argparse
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
import setup_backend as b
from setup_state import CalibrationProgress,board_state,source_text,GREY,AMBER,RED
from setup_wifi import interfaces,join_wifi,restore_wifi
from scv2_dashboard import Dashboard,T2_FIELDS,demo_sample
from PySide6 import QtWidgets


def sample():
    s={f.name:0 for f in T2_FIELDS};s.update(demo_sample(1))
    s.update(algo=2,decision=4,feedback=1,can_link=1,can_p_valid=1,can_p_fresh=1,
             can_e_valid=1,can_e_fresh=1,swen_out=1,uvlo=0,vb_mV=24000,vc_mV=20000,
             vcap_max_mV=26300,gain_p_ppm=1000000,gain_n_ppm=1000000,
             held_budget_mW=70000,controller_ms=1)
    return s


def diag():
    return dict(uid='000000010000000200000003',build_tag='2DF9BBF6',gain_eligible=3,
                last_rejection=0,weight_ppm=100,sigma_mJ=100,residual_mJ=50)


STM_TEXT='''ST-LINK SN  : PROBE123
Device ID : 0x468
Flash size : 128 KBytes
nSWBOOT0 : 0x0
nBOOT0 : 0x1
nBOOT1 : 0x1
'''
ESP_TEXT='Chip is ESP32-D0WD-V3 (revision v3.1)\nMAC: 00:4b:12:ed:fd:f0\nDetected flash size: 4MB\n'


class BundleTests(unittest.TestCase):
    def test_bundled_manifest_and_boundaries(self):
        m=b.load_bundle();self.assertEqual(m['devices']['stm32']['profile']['application']['maximum_bytes'],118784)
        alterations=[lambda m:m.update(schema=2),lambda m:m['devices']['stm32']['profile']['option_bytes'].update(RDP=0),
            lambda m:m['devices']['stm32']['artifacts']['SCV2_Firmware.bin'].update(bytes=118785),
            lambda m:m['devices']['stm32']['artifacts']['SCV2_Firmware.bin'].update(url='https://example.com/firmware.bin'),
            lambda m:m['devices']['stm32']['profile'].update(mass_erase=True),
            lambda m:m['devices']['esp32']['profile'].update(efuse_writes=True),
            lambda m:m['devices']['esp32']['firmware'].update(address=65536)]
        for change in alterations:
            wrong=deepcopy(m);change(wrong)
            with self.subTest(wrong=wrong),self.assertRaises(ValueError):b.validate_bundle(wrong)

    def test_corrupt_download_does_not_replace_good_file_and_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'x.bin';path.write_bytes(b'prior')
            response=io.BytesIO(b'oversized');response.url='https://example.com/test'
            with patch.object(b,'urlopen',return_value=response),self.assertRaises(ValueError):
                b.download(response.url,path,3,'0'*64)
            self.assertEqual(path.read_bytes(),b'prior');self.assertFalse(path.with_suffix('.bin.part').exists())

    def test_cached_verified_firmware_needs_no_network_and_cancel_cleans_part(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'x';path.write_bytes(b'abc')
            digest=b.hashlib.sha256(b'abc').hexdigest()
            with patch.object(b,'urlopen',side_effect=AssertionError('offline')):
                self.assertEqual(b.download('https://unused',path,3,digest),path)
            cancel=threading.Event();cancel.set();response=io.BytesIO(b'abc');response.url='https://example.com/x'
            with patch.object(b,'urlopen',return_value=response),self.assertRaises(InterruptedError):
                b.download(response.url,Path(folder)/'new',3,digest,cancel)
            self.assertFalse((Path(folder)/'new.part').exists())


class ProgrammerTests(unittest.TestCase):
    def test_wrong_chip_size_uid_or_missing_options_is_rejected(self):
        uid=struct.pack('<III',1,2,3)
        self.assertEqual(b.parse_stm_identity(STM_TEXT,uid)['uid'],'000000010000000200000003')
        self.assertEqual(b.parse_stm_identity(STM_TEXT.replace('Flash size','NVM size'),uid)['flash_bytes'],131072)
        for text in (STM_TEXT.replace('0x468','0x466'),STM_TEXT.replace('128 K','64 K'),STM_TEXT.replace('nBOOT1','something')):
            with self.assertRaises(ValueError):b.parse_stm_identity(text,uid)
        with self.assertRaises(ValueError):b.parse_stm_identity(STM_TEXT,b'\xff'*12)
        self.assertEqual(b.parse_esp_identity(ESP_TEXT)['target'],'esp32')
        for text in (ESP_TEXT.replace('ESP32-D0WD','ESP32-S3'),ESP_TEXT.replace('4MB','2MB')):
            with self.assertRaises(ValueError):b.parse_esp_identity(text)

    def test_programming_rechecks_uid_before_any_write(self):
        m=b.load_bundle();identity={'uid':'A','probe':'P','options':{'nBOOT0':0,'nBOOT1':1,'nSWBOOT0':1}}
        calls=[]
        with patch.object(b,'verified',return_value=True),patch.object(b,'inspect_stm',return_value=identity|{'uid':'B'}),patch.object(b,'tool_command',return_value=['cube']),self.assertRaisesRegex(ValueError,'changed'):
            b.program_stm('cube','image',m,identity,'folder',lambda cmd,**kw:calls.append(cmd))
        self.assertEqual(calls,[])

    def test_flash_writes_only_application_and_allowlisted_option_differences(self):
        m=b.load_bundle();before={'uid':'A','probe':'P','options':{'nBOOT0':0,'nBOOT1':1,'nSWBOOT0':1}}
        after=before|{'options':m['devices']['stm32']['profile']['option_bytes']}
        calls=[]
        with tempfile.TemporaryDirectory() as folder:
            for name in ('recheck','after'):
                p=Path(folder)/name;p.mkdir();(p/'persistent-before.bin').write_bytes(b'unchanged')
            with patch.object(b,'verified',return_value=True),patch.object(b,'inspect_stm',side_effect=[before,after]),patch.object(b,'tool_command',return_value=['cube']):
                result=b.program_stm('cube','image',m,before,folder,lambda cmd,**kw:calls.append(cmd))
        self.assertIn(['-d','image','0x08000000','-v','-rst'],[c[-5:] for c in calls])
        option=next(c[c.index('-ob')+1:] for c in calls if '-ob' in c)
        self.assertCountEqual(option,['nSWBOOT0=0','nBOOT0=1','-rst'])
        self.assertFalse(any('-e' in c or 'RDP' in ' '.join(c) for c in calls))
        self.assertFalse(result['boot_verified']);self.assertTrue(result['persistent_readback_equal'])

    def test_failed_tool_and_timeout_are_errors(self):
        with self.assertRaisesRegex(RuntimeError,'Tool failed'):
            b.Runner()([sys.executable,'-c','raise SystemExit(3)'])
        with self.assertRaisesRegex(RuntimeError,'timeout'):
            b.Runner()([sys.executable,'-c','import time;time.sleep(10)'],timeout=.1)

    def test_esp_stays_in_bootloader_until_complete_image_verifies(self):
        identity=b.parse_esp_identity(ESP_TEXT);calls=[]
        with patch.object(b,'verified',return_value=True),patch.object(b,'inspect_esp',return_value=identity),patch.object(b,'tool_command',return_value=['esptool']):
            b.program_esp('esptool','COM-test','image',b.load_bundle(),identity,lambda cmd,**kwargs:calls.append(cmd))
        self.assertEqual(calls[0][calls[0].index('--after')+1],'no_reset')
        self.assertIn('verify_flash',calls[1]);self.assertNotIn('--after',calls[1])


class StateTests(unittest.TestCase):
    def test_stale_is_unknown_can_packet_dropout_is_amber_and_uart_wins_by_report(self):
        s=sample()
        self.assertTrue(all(v[0]==GREY for v in board_state(s,False).values()))
        s.update(can_e_fresh=0,feedback=3)
        self.assertEqual(board_state(s,True)['can'][0],AMBER)
        self.assertIn('Command stale: holding budget',source_text(s,True));self.assertIn('reported budget 70 W',source_text(s,True))
        s.update(decision=5,uart_p_valid=1,uart_p_fresh=1,uart_e_valid=1,uart_e_fresh=1)
        self.assertIn('UART',source_text(s,True));self.assertEqual('SELECTED',board_state(s,True)['uart'][1])
        s.update(uvlo=1);self.assertEqual(board_state(s,True)['bus'][0],RED)

    def test_idle_counter_jumps_ineligible_and_rejected_windows_cannot_settle(self):
        p=CalibrationProgress();s=sample();d=diag();p.observe(s,d,0)
        for i in range(100):p.observe(s,d,0)
        self.assertEqual(len(p.points['p']),0)
        s.update(controller_ms=2,learn_accept=8,windows_p=8);p.observe(s,d,0)
        self.assertEqual(len(p.points['p']),0)
        for i in range(20):
            s.update(controller_ms=3+i,learn_accept=9+i,windows_p=9+i)
            p.observe(s,d|{'gain_eligible':0},0)
        self.assertEqual(len(p.points['p']),0)
        self.assertNotIn('stable on observed',p.summary(s,d))

    def test_bounded_qualified_updates_identity_reset_and_uncertainty_check(self):
        p=CalibrationProgress();s=sample();d=diag();p.identity('A');p.observe(s,d,0)
        for i in range(1,50):
            s.update(controller_ms=i+1,learn_accept=i,windows_p=i,windows_n=i);p.observe(s,d,0)
        self.assertEqual(len(p.points['p']),20);self.assertEqual(len(p.points['n']),20)
        self.assertIn('stable on observed',p.summary(s,d))
        self.assertNotIn('stable on observed',p.summary(s,d|{'residual_mJ':10000}))
        self.assertNotIn('stable on observed',p.summary(s,d,False))
        p.identity('B');self.assertEqual(len(p.points['p']),0)


class WifiTests(unittest.TestCase):
    def test_permission_or_localized_output_falls_back_without_connecting(self):
        with self.assertRaisesRegex(RuntimeError,'manually'):interfaces(lambda _: 'Access denied')

    def test_failed_join_restores_previous_network_and_removes_temporary_profile(self):
        snapshot={'Wi-Fi':{'State':'connected','Profile':'Previous','SSID':'Home'}};calls=[]
        def run(args,**kwargs):
            calls.append(args)
            if args[:3]==['netsh','wlan','connect'] and not any('Previous' in x for x in args):raise RuntimeError('Association denied')
            return 'ok'
        with tempfile.TemporaryDirectory() as folder,patch('setup_wifi.interfaces',return_value=snapshot),patch('setup_wifi.Runner',return_value=run):
            with self.assertRaisesRegex(RuntimeError,'denied'):join_wifi('Wi-Fi','SCV2-Bridge-ABCDEF','33013401',folder)
            self.assertFalse((Path(folder)/'wifi-recovery.json').exists())
        self.assertTrue(any('name=Previous' in c for c in calls))
        self.assertTrue(any(c[:4]==['netsh','wlan','delete','profile'] for c in calls))


class SetupUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_join_existing_bridge_does_not_require_firmware_downloads(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(b,'data_root',return_value=Path(folder)):
            w=Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='tcp',baud=115200,
                port=None,tcp_host='192.168.4.1',tcp_port=8881,packet_timeout=3))
            try:
                page=w.setup
                self.assertEqual(page.images,{})
                page.adapter.setEditText('Wi-Fi');page.ssid.setText('SCV2-Bridge-ABCDEF')
                with patch('setup_page.QtWidgets.QMessageBox.question',return_value=QtWidgets.QMessageBox.StandardButton.Yes) as confirm,patch.object(page,'start') as start:
                    page.join_wifi()
                confirm.assert_called_once()
                self.assertEqual(start.call_args.args[0],'Join bridge Wi-Fi')
            finally:w.close();self.app.processEvents()

    def test_single_calibration_page_guarded_programming_and_stale_display(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(b,'data_root',return_value=Path(folder)):
            args=argparse.Namespace(demo=False,exit_after=None,transport='tcp',baud=115200,port=None,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3)
            w=Dashboard(args)
            try:
                page=w.setup
                self.assertEqual([w.tabs.tabText(i) for i in range(w.tabs.count())],['HUD','Setup','Readouts','Graphs','USB CLI','LT8708 debug']);self.assertEqual(w.tabs.indexOf(w.adaptive),-1)
                self.assertFalse(page.program_button.isEnabled());self.assertFalse(page.bus_off.isChecked())
                w.consume_sample(sample());page.refresh();self.assertEqual(w.hud_page.monitor.dials['bus'].value,24)
                w.hud_page.refresh_quality(w.hud_page.received_at+4);self.assertIsNone(w.hud_page.monitor.dials['bus'].value)
                self.assertFalse(w.adaptive.reset.isEnabled())
                self.assertIsNone(page.job)
            finally:w.close();self.app.processEvents()

    def test_missing_selected_stm32_does_not_switch_to_esp_com(self):
        from types import SimpleNamespace
        esp=SimpleNamespace(device='COM5',description='ESP USB',vid=0x10c4,pid=0xea60)
        stm=SimpleNamespace(device='COM8',description='STM32 USB',vid=0x0483,pid=0x5740)
        with tempfile.TemporaryDirectory() as folder,patch.object(b,'data_root',return_value=Path(folder)),patch('scv2_dashboard.list_ports.comports',return_value=[esp,stm]) as ports:
            args=argparse.Namespace(demo=False,exit_after=None,transport='serial',baud=115200,port=None,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3)
            w=Dashboard(args)
            try:
                self.assertEqual(w.selected_port(),'COM8')
                ports.return_value=[esp];w.refresh_ports();self.assertEqual(w.selected_port(),'COM8')
                self.assertIn('waiting',w.port_combo.currentText())
                ports.return_value=[esp,stm];w.refresh_ports();self.assertEqual(w.selected_port(),'COM8')
            finally:w.close();self.app.processEvents()


if __name__=='__main__':unittest.main()
