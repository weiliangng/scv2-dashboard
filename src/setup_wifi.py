"""Opt-in current-user Windows WLAN onboarding, with an explicit restore handle.

Uses netsh without a shell. Unsupported/localized/permission-denied discovery
fails closed to Windows' manual Wi-Fi UI rather than guessing an adapter/profile.
"""
import json
from pathlib import Path
import re
import tempfile
import time
import uuid
from xml.sax.saxutils import escape
from setup_backend import Runner


def interfaces(run):
    text=run(['netsh','wlan','show','interfaces'])
    result={}
    for block in re.split(r'\r?\n\s*Name\s*:\s*',text)[1:]:
        name=block.splitlines()[0].strip()
        fields=dict(re.findall(r'^\s*([^:\r\n]+?)\s*:\s*(.*?)\s*$',block,re.M))
        if fields.get('State') not in ('connected','disconnected'):continue
        result[name]=fields
    if not result:raise RuntimeError('Cannot identify WLAN adapters. Allow Windows location access or connect manually in Windows Wi-Fi settings. Automatic helper currently requires English netsh output.')
    return result


def restore_wifi(state,log=lambda _:None):
    run=Runner(log)  # Restoration must work even after cancellation.
    interface=state['interface'];profile=state.get('previous_profile')
    if profile:
        run(['netsh','wlan','connect','name='+profile,'interface='+interface])
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            current=interfaces(run).get(interface,{})
            if current.get('State')=='connected' and current.get('Profile')==profile:break
            time.sleep(.5)
        else:raise RuntimeError('Previous Wi-Fi profile has not reconnected. Use Windows Wi-Fi settings; recovery details are saved locally.')
    else:run(['netsh','wlan','disconnect','interface='+interface])
    run(['netsh','wlan','delete','profile','name='+state['temporary_profile'],'interface='+interface])
    Path(state['recovery_file']).unlink(missing_ok=True)
    return 'Previous Wi-Fi restored' if profile else 'Bridge Wi-Fi disconnected'


def join_wifi(interface,ssid,password,root,cancel=None,log=lambda _:None):
    if not re.fullmatch(r'SCV2-Bridge-[A-Fa-f0-9]{6}',ssid):raise ValueError('Use the exact SCV2-Bridge-XXXXXX SSID')
    if not 8<=len(password)<=63:raise ValueError('Wi-Fi password must be 8–63 characters')
    run=Runner(log,cancel);all_interfaces=interfaces(run)
    if interface not in all_interfaces:raise ValueError('Select an adapter listed by Windows; a managed secondary adapter is not necessarily independently connectable')
    current=all_interfaces[interface]
    if current['State']=='connected' and not current.get('Profile'):raise ValueError('Cannot save previous profile; use Windows Wi-Fi manually')
    if current.get('SSID')==ssid:raise ValueError('Already associated; use Check bridge status, or Windows Wi-Fi to leave it')
    name='SCV2-Setup-'+uuid.uuid4().hex
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    recovery=root/'wifi-recovery.json'
    if recovery.exists():raise ValueError('Restore the previous pending Wi-Fi session first')
    state={'interface':interface,'previous_profile':current.get('Profile') if current['State']=='connected' else None,
           'previous_ssid':current.get('SSID'),'target_ssid':ssid,'temporary_profile':name,'recovery_file':str(recovery)}
    recovery.write_text(json.dumps(state,indent=2),encoding='utf-8')
    xml=('<?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
         f'<name>{name}</name><SSIDConfig><SSID><name>{escape(ssid)}</name></SSID></SSIDConfig>'
         '<connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security><authEncryption>'
         '<authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>'
         f'<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>{escape(password)}</keyMaterial>'
         '</sharedKey></security></MSM></WLANProfile>')
    try:
        with tempfile.TemporaryDirectory(prefix='scv2-wlan-') as temporary:
            path=Path(temporary)/'profile.xml';path.write_text(xml,encoding='utf-8')
            run(['netsh','wlan','add','profile','filename='+str(path),'interface='+interface,'user=current'])
        run(['netsh','wlan','connect','name='+name,'interface='+interface])
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            if cancel and cancel.is_set():raise InterruptedError('Wi-Fi join cancelled')
            now=interfaces(run).get(interface,{})
            if now.get('State')=='connected' and now.get('SSID')==ssid:return state
            time.sleep(.5)
        raise RuntimeError('Bridge Wi-Fi association timed out. Check ESP power/SSID, or connect manually.')
    except Exception:
        try:restore_wifi(state,log)
        except Exception as failure:log('Restoration needs attention: '+str(failure))
        raise
