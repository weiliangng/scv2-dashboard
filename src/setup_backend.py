"""Bring-up I/O. No control, fitting, or simulator policy is implemented here.

All subprocess arguments are lists (never shell text). Call from a worker thread.
Programming is a separate explicit transaction, never a side effect of discovery.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlparse
from urllib.request import urlopen
import zipfile

BUNDLE_URL = 'https://raw.githubusercontent.com/weiliangng/scv2-dashboard/main/firmware/bundle.json'
ESPTOOL_URL = 'https://github.com/espressif/esptool/releases/download/v4.11.0/esptool-v4.11.0-windows-amd64.zip'
ESPTOOL_SHA = '0edab659cca62df69c91a80cc685c1c3bbdefb7eff53abf43c2b902a735ad2f9'
ESPTOOL_SIZE = 43711619


def resource(name):
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / name


def data_root():
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'SCV2'


def load_bundle(path=None):
    doc = json.loads(Path(path or resource('firmware/bundle.json')).read_text(encoding='utf-8'))
    validate_bundle(doc)
    return doc


def validate_bundle(m):
    """This app supports these reviewed layouts only; a manifest cannot expand them."""
    if m.get('schema') != 1 or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', m.get('bundle_id', '')):
        raise ValueError('Unsupported firmware bundle schema or identifier')
    if m.get('telemetry') != {'T1': 69, 'T2': 93, 'D1': 21, 'envelope': 'W1'}:
        raise ValueError('Bundle telemetry requires a different dashboard')
    for target, repo, image, address, maximum in (
        ('stm32', 'scv2', 'SCV2_Firmware.bin', 0x08000000, 116*1024),
        ('esp32', 'ESP-Serial-Bridge', 'ESP_Bridge_Full.bin', 0, 4*1024*1024),
    ):
        d = m['devices'][target]; p = d['profile']; a = d['artifacts'][image]
        if not re.fullmatch('[0-9a-f]{40}', d['artifact_commit']):
            raise ValueError('Firmware URL must be pinned to a commit')
        if not re.fullmatch('[0-9a-f]{40}', d['firmware']['commit']):
            raise ValueError('Missing source commit')
        expected = f"https://raw.githubusercontent.com/weiliangng/{repo}/{d['artifact_commit']}/releases/{m['bundle_id']}/{image}"
        if a['url'] != expected or not re.fullmatch('[0-9a-f]{64}', a['sha256']):
            raise ValueError('Unexpected firmware origin or invalid digest')
        if type(a['bytes']) is not int or not 0 < a['bytes'] <= maximum:
            raise ValueError('Image crosses the permitted flash boundary')
        if d['firmware']['image'] != image or d['firmware']['address'] != address:
            raise ValueError('Unexpected image/offset')
        if target == 'stm32':
            if (p['target'] != 'STM32G431xB' or p['flash_bytes'] != 131072 or p['page_bytes'] != 2048
                or p['application'] != {'address': address, 'maximum_bytes': maximum}
                or p['option_bytes'] != {'nSWBOOT0': 0, 'nBOOT0': 1, 'nBOOT1': 1}
                or p['preserve'] != [{'name':'crash_journal','first_page':58,'pages':2},
                                     {'name':'calibration_eeprom','first_page':60,'pages':4}]
                or p['mass_erase'] is not False or p['requires_dc_bus_off'] is not True):
                raise ValueError('Unreviewed STM32 flash/option-byte policy')
            if not re.fullmatch('[0-9A-F]{8}', d['firmware']['d1_build_tag']):
                raise ValueError('Missing STM32 boot identity')
        elif (p['target'] != 'esp32' or p['flash_bytes'] != 4194304 or a['bytes'] != 4194304
              or p['complete_image_address'] != 0 or p['efuse_writes'] is not False
              or p['network_to_uart'] is not False or p['flash_mode'] != 'dio' or p['flash_frequency'] != '40m'):
            raise ValueError('Unsupported ESP32 image/layout')
    return m


def verified(path, a):
    path = Path(path)
    return path.is_file() and path.stat().st_size == a['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest() == a['sha256']


def download(url, path, size, digest, cancel=None):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    if verified(path, {'bytes': size, 'sha256': digest}): return path
    part = path.with_suffix(path.suffix+'.part')
    total = 0; h = hashlib.sha256()
    try:
        with urlopen(url, timeout=15) as response, part.open('wb') as out:
            if urlparse(response.url).scheme != 'https': raise ValueError('Insecure download redirect')
            while True:
                if cancel and cancel.is_set(): raise InterruptedError('Download cancelled')
                block = response.read(min(65536, size+1-total))
                if not block: break
                total += len(block)
                if total > size: raise ValueError('Download exceeded declared size')
                h.update(block); out.write(block)
        if total != size or h.hexdigest() != digest: raise ValueError('Download size/SHA-256 mismatch')
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return path


def cache_bundle(m, root, cancel=None, log=lambda _:None):
    validate_bundle(m)
    results = {}
    for target, name in (('stm32','SCV2_Firmware.bin'), ('esp32','ESP_Bridge_Full.bin')):
        a = m['devices'][target]['artifacts'][name]
        log(f'Verifying/downloading {name} ({a["bytes"]} bytes)')
        results[target] = str(download(a['url'], Path(root)/'cache'/a['sha256']/name, a['bytes'], a['sha256'], cancel))
    return results


def fetch_bundle(root):
    with urlopen(BUNDLE_URL, timeout=15) as response: data=response.read(131073)
    if len(data)>131072: raise ValueError('Oversized bundle manifest')
    m=json.loads(data); validate_bundle(m)
    path=Path(root)/'bundle.json';path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(m,indent=2)+'\n',encoding='utf-8')
    return m


class Runner:
    def __init__(self, log=lambda _:None, cancel=None):
        self.log=log; self.cancel=cancel or threading.Event()

    def __call__(self, args, timeout=45):
        if self.cancel.is_set(): raise InterruptedError('Operation cancelled')
        self.log('> '+' '.join(map(str,args)))
        flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
        with tempfile.TemporaryFile() as output:
            p=subprocess.Popen(list(map(str,args)),stdout=output,stderr=subprocess.STDOUT,creationflags=flags)
            deadline=time.monotonic()+timeout
            error=None
            while p.poll() is None:
                if self.cancel.is_set() or time.monotonic()>deadline or output.tell()>2*1024*1024:
                    error='Cancelled' if self.cancel.is_set() else 'Tool timeout/output limit'
                    p.terminate()
                    try:p.wait(timeout=2)
                    except subprocess.TimeoutExpired:p.kill();p.wait()
                    break
                time.sleep(.05)
            output.seek(0);text=output.read(2*1024*1024).decode('utf-8',errors='replace')
        text=re.sub(r'\x1b\[[0-9;]*m','',text)
        self.log(text)
        if error:raise RuntimeError(error+'; programming may be incomplete. Keep bus off and retry.')
        if p.returncode or re.search(r'(?im)^\s*Error\s*:',text):raise RuntimeError(f'Tool failed ({p.returncode}): {text[-1600:]}')
        return text


def discover_tools(root):
    cube=[]
    for base in (Path('C:/ST'),Path(os.environ.get('ProgramFiles','C:/Program Files'))/'STMicroelectronics'):
        if base.is_dir(): cube.extend(base.glob('*/STM32CubeProgrammer/bin/STM32_Programmer_CLI.exe'));cube.extend(base.glob('*/bin/STM32_Programmer_CLI.exe'))
    cube_path=shutil.which('STM32_Programmer_CLI') or next((str(p) for p in sorted(cube,reverse=True)), '')
    esp=shutil.which('esptool.exe') or next((str(p) for p in (Path(root)/'tools').glob('**/esptool.exe')), '')
    return {'cube':cube_path,'esptool':esp}


def provision_esptool(root,cancel=None,log=lambda _:None):
    if sys.platform!='win32':raise ValueError('Use an installed esptool 4.11 on this OS')
    archive=download(ESPTOOL_URL,Path(root)/'cache'/ESPTOOL_SHA/'esptool.zip',ESPTOOL_SIZE,ESPTOOL_SHA,cancel)
    destination=Path(root)/'tools/esptool-4.11.0';destination.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        total=0
        for item in z.infolist():
            target=(destination/item.filename).resolve()
            if not target.is_relative_to(destination.resolve()):raise ValueError('Invalid tool archive path')
            total+=item.file_size
            if total>250*1024*1024:raise ValueError('Tool extraction limit exceeded')
        z.extractall(destination)
    exe=next(destination.glob('**/esptool.exe'),None)
    if exe is None:raise ValueError('Official archive lacks esptool.exe')
    text=Runner(log,cancel)([exe,'version'])
    if '4.11.0' not in text:raise ValueError('Unexpected esptool version')
    return str(exe)


def tool_command(path):
    if not Path(path).is_file():raise ValueError('Select an installed programmer executable')
    # An advanced .py selection is supported only in source runs; packaged users get standalone esptool.
    if str(path).endswith('.py'):
        if getattr(sys,'frozen',False):raise ValueError('Select standalone esptool.exe in the packaged app')
        return [sys.executable,str(path)]
    return [str(path)]


def parse_stm_identity(text, uid_bytes):
    device=re.search(r'Device ID\s*:\s*(0x[0-9a-f]+)',text,re.I)
    flash=re.search(r'(?:Flash|NVM) size\s*:\s*(\d+)\s*K',text,re.I)
    probe=re.search(r'ST-LINK\s+SN\s*:\s*(\w+)',text,re.I)
    if not device or int(device[1],16)!=0x468 or not flash or int(flash[1])!=128 or not probe:
        raise ValueError('Expected STM32G431, device 0x468, 128 KiB and a uniquely identified ST-LINK')
    if len(uid_bytes)!=12 or uid_bytes in (b'\xff'*12,b'\0'*12):raise ValueError('Invalid STM32 UID readback')
    options={}
    for name in ('nSWBOOT0','nBOOT0','nBOOT1'):
        match=re.search(r'\b'+name+r'\s*:\s*(0x[0-9A-Fa-f]+|[01])\b',text)
        if not match:raise ValueError('Missing option byte '+name)
        options[name]=int(match[1],0)
    return {'uid':''.join(f'{v:08X}' for v in struct.unpack('<III',uid_bytes)), 'probe':probe[1], 'device_id':0x468, 'flash_bytes':131072, 'options':options}


def inspect_stm(cube, folder, run, probe=None):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    if not probe:
        probes=re.findall(r'ST-LINK\s+SN\s*:\s*(\w+)',run(tool_command(cube)+['-l','stlink']),re.I)
        if len(probes)!=1:raise ValueError('Connect exactly one ST-LINK, or enter its serial number explicitly')
        probe=probes[0]
    cmd=tool_command(cube)+['-c','port=SWD','mode=UR','freq=1000']
    if probe:cmd+=['sn='+probe]
    # Inspecting is an explicit bus-off reset transaction too.
    text=run(cmd+['-ob','displ','-u','0x1FFF7590','12',folder/'uid.bin','-rst'])
    identity=parse_stm_identity(text,(folder/'uid.bin').read_bytes())
    (folder/'options-before.txt').write_text(text,encoding='utf-8')
    run(tool_command(cube)+['-c','port=SWD','mode=UR','freq=1000','sn='+identity['probe'],
                            '-u','0x0801D000','12288',folder/'persistent-before.bin','-rst'])
    if (folder/'persistent-before.bin').stat().st_size!=12288:raise ValueError('Incomplete persistence backup; programming blocked')
    (folder/'identity.json').write_text(json.dumps(identity,indent=2),encoding='utf-8')
    return identity


def program_stm(cube,image,m,inspected,folder,run):
    validate_bundle(m);a=m['devices']['stm32']['artifacts']['SCV2_Firmware.bin']
    if not verified(image,a):raise ValueError('STM32 image is not the verified bundle image')
    current=inspect_stm(cube,Path(folder)/'recheck',run,inspected['probe'])
    if current['uid']!=inspected['uid']:raise ValueError('STM32 changed since inspection; inspect the new board first')
    cmd=tool_command(cube)+['-c','port=SWD','mode=UR','freq=1000','sn='+current['probe']]
    # Reset before disconnecting the debugger: the RAM flash loader can contain
    # a debug trap and must not be left as the running application on detach.
    run(cmd+['-d',image,'0x08000000','-v','-rst'],timeout=120)
    expected=m['devices']['stm32']['profile']['option_bytes']
    changes=[f'{k}={v}' for k,v in expected.items() if current['options'][k]!=v]
    if changes:run(cmd+['-ob']+changes+['-rst'],timeout=90)
    after=inspect_stm(cube,Path(folder)/'after',run,current['probe'])
    if after['uid']!=current['uid'] or after['options']!=expected:raise ValueError('Identity/option-byte readback mismatch')
    before=(Path(folder)/'recheck/persistent-before.bin').read_bytes()
    after_data=(Path(folder)/'after/persistent-before.bin').read_bytes()
    # Application may legitimately checkpoint/journal after reset. Keep both snapshots rather than claim equality.
    return {'programmed':True,'identity':after,'persistent_readback_equal':before==after_data,
            'boot_verified':False,'next':'Connect USB and check fresh D1 identity/build and safe T2; flash verification is not boot proof.'}


def parse_esp_identity(text):
    mac=re.search(r'MAC:\s*([0-9a-f:]{17})',text,re.I)
    if not re.search(r'Chip is ESP32(?:-(?:D[02]WD[A-Z0-9-]*|U4WDH|PICO[A-Z0-9-]*))? (?:\(|$)',text,re.M) or not mac or 'Detected flash size: 4MB' not in text:
        raise ValueError('Expected classic ESP32 with detected 4 MB flash and MAC')
    return {'mac':mac[1].upper(),'flash_bytes':4194304,'target':'esp32'}


def inspect_esp(esp,port,run):
    if not port:raise ValueError('Select the ESP USB COM port')
    return parse_esp_identity(run(tool_command(esp)+['--chip','esp32','--port',port,'flash_id']))


def program_esp(esp,port,image,m,identity,run):
    validate_bundle(m);a=m['devices']['esp32']['artifacts']['ESP_Bridge_Full.bin']
    if not verified(image,a):raise ValueError('ESP image is not the verified bundle image')
    if inspect_esp(esp,port,run)!=identity:raise ValueError('ESP changed since inspection')
    cmd=tool_command(esp)+['--chip','esp32','--port',port,'--baud','460800']
    # Do not let normal boot initialize NVS/RF data before verifying a complete image.
    run(cmd+['--after','no_reset','write_flash','--flash_mode','dio','--flash_freq','40m','--flash_size','4MB','0x0',image],timeout=180)
    run(cmd+['verify_flash','0x0',image],timeout=120)
    return {'programmed':True,'identity':identity,'boot_verified':False,'next':'Check bridge /status identity, then fresh STM32 T2/D1 over TCP.'}


def bridge_status(host):
    if not re.fullmatch(r'[a-zA-Z0-9.:-]{1,200}',host):raise ValueError('Invalid bridge host')
    with urlopen(f'http://{host}/status',timeout=3) as r:data=r.read(8193)
    if len(data)>8192:raise ValueError('Bridge status too large')
    value=json.loads(data)
    if not isinstance(value,dict) or 'source_id' not in value:raise ValueError('Not an SCV2 bridge status response')
    return value


def write_report(folder, name, value):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    path=folder/name;path.write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8');return path


def new_transaction(root):
    return Path(root)/'bringup'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-%fZ')
