"""Package already-built, local firmware candidates. Never programs or publishes.

Run the firmware builds/tests first. Target profiles remain owned by their repos.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


def run(*args, cwd=None):
    return subprocess.check_output([str(a) for a in args], cwd=cwd, text=True, encoding='utf-8').strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def provenance(root, folders, files):
    paths = [root / name for name in files]
    for folder in folders:
        paths.extend(p for p in (root / folder).rglob('*') if p.is_file())
    hashes = {p.relative_to(root).as_posix(): sha(p) for p in sorted(set(paths))}
    git = ['git', '-c', f'safe.directory={root.as_posix()}']
    return {'commit': run(*git, 'rev-parse', 'HEAD', cwd=root),
            'dirty': bool(run(*git, 'status', '--porcelain', cwd=root)),
            'source_sha256': hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
            'files': hashes}


def main():
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--id', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--scv2', type=Path, default=repo.parent/'scv2')
    parser.add_argument('--bridge', type=Path, default=repo.parent/'ESP-Serial-Bridge')
    parser.add_argument('--arm-tools', type=Path, required=True)
    parser.add_argument('--pio-core', type=Path, required=True)
    args = parser.parse_args()
    stm, esp, out = args.scv2.resolve(), args.bridge.resolve(), args.out.resolve()
    if out.exists() and any(out.iterdir()):
        parser.error('Use an empty output directory to avoid silently replacing a candidate.')
    out.mkdir(parents=True, exist_ok=True)
    profiles = {'stm32': json.loads((stm/'provisioning/stm32g431xb.json').read_text()),
                'esp32': json.loads((esp/'provisioning/esp32dev.json').read_text())}
    arm = lambda name: args.arm_tools/(name + ('.exe' if sys.platform == 'win32' else ''))
    elf = stm/'build/MinSizeRel/test.elf'
    for extension in ('elf', 'map'):
        shutil.copy2(stm/f'build/MinSizeRel/test.{extension}', out/f'SCV2_Firmware.{extension}')
    for kind, extension in (('binary', 'bin'), ('ihex', 'hex')):
        run(arm('arm-none-eabi-objcopy'), '-O', kind, elf, out/f'SCV2_Firmware.{extension}')
    if (out/'SCV2_Firmware.bin').stat().st_size > profiles['stm32']['application']['maximum_bytes']:
        raise RuntimeError('STM32 application overlaps persistent flash regions')
    notes = run(arm('arm-none-eabi-readelf'), '-n', elf)
    build_id = re.search(r'Build ID: ([0-9a-f]+)', notes).group(1)
    build_tag = f'{int.from_bytes(bytes.fromhex(build_id[:8]), "little"):08X}'

    build = esp/'.pio/build/esp32dev'
    for extension in ('bin', 'elf', 'map'):
        shutil.copy2(build/f'firmware.{extension}', out/f'ESP_Bridge_Application.{extension}')
    source_id = runpy.run_path(str(esp/'scripts/source_identity.py'))['source_identity'](esp)
    if source_id[:16].encode() not in (build/'firmware.bin').read_bytes():
        raise RuntimeError('ESP source identity does not match the application; rebuild it first')
    pio_python = args.pio_core/('penv/Scripts/python.exe' if sys.platform == 'win32' else 'penv/bin/python')
    esptool = args.pio_core/'packages/tool-esptoolpy/esptool.py'
    profile = profiles['esp32']
    run(pio_python, esptool, '--chip', profile['target'], 'merge_bin',
        '--flash_mode', profile['flash_mode'], '--flash_freq', profile['flash_frequency'],
        '--flash_size', '4MB', '--fill-flash-size', '4MB', '-o', out/'ESP_Bridge_Full.bin',
        '0x1000', build/'bootloader.bin', '0x8000', build/'partitions.bin',
        '0xe000', args.pio_core/'packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin',
        '0x10000', build/'firmware.bin')
    full = (out/'ESP_Bridge_Full.bin').read_bytes()
    if len(full) != profile['flash_bytes']:
        raise RuntimeError('Unexpected ESP full image size')
    for address, path in ((0x8000, build/'partitions.bin'), (0xe000, args.pio_core/'packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin'),
                          (0x10000, build/'firmware.bin')):
        data = path.read_bytes()
        if full[address:address+len(data)] != data:
            raise RuntimeError(f'Merged ESP image differs at {address:#x}')

    inventories = {
        'stm32': provenance(stm, ('Core', 'Drivers', 'Middlewares', 'USB_DEVICE', 'cmake'),
            ('CMakeLists.txt', 'CMakePresets.json', 'STM32G431XX_FLASH.ld', 'provisioning/stm32g431xb.json')),
        'esp32': provenance(esp, ('src', 'scripts'),
            ('ESP-Serial-Bridge.ino', 'config.h', 'platformio.ini', 'scv2_wireless.h', 'scv2_protocol.h', 'provisioning/esp32dev.json'))}
    # Python caches are not source inputs.
    for p in inventories.values():
        p['files'] = {k:v for k,v in p['files'].items() if '__pycache__' not in k}
        p['source_sha256'] = hashlib.sha256(json.dumps(p['files'],sort_keys=True).encode()).hexdigest()
    (out/'source-inventory.json').write_text(json.dumps(inventories, indent=2)+'\n')
    manifest = {'schema': 1, 'bundle_id': args.id, 'status': 'local_candidate_not_hardware_verified',
        'published': False, 'profiles': profiles,
        'stm32': {'build_id': build_id, 'd1_build_tag': build_tag, 'image': 'SCV2_Firmware.bin',
                  'address': profiles['stm32']['application']['address'],
                  **{k:v for k,v in inventories['stm32'].items() if k!='files'}},
        'esp32': {'source_id': source_id[:16], 'image': 'ESP_Bridge_Full.bin', 'address': 0,
                  **{k:v for k,v in inventories['esp32'].items() if k!='files'}},
        'telemetry': {'t1_values': 69, 't2_values': 93, 'd1_values': 21, 'd1_period_ms': 1000,
                      'wireless_envelope': 'W1', 'requires_dashboard': 'D1-aware dashboard build'},
        'artifacts': {p.name: {'bytes':p.stat().st_size, 'sha256':sha(p)} for p in sorted(out.iterdir()) if p.is_file()}}
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    (out/'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in sorted(out.iterdir()) if p.is_file()))
    print(json.dumps({'directory': str(out), 'stm32_build_tag': build_tag, 'esp_source_id': source_id[:16]}, indent=2))


if __name__ == '__main__':
    main()
