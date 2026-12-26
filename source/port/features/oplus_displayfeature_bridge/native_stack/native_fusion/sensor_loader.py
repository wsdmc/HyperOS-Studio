"""Add the source-built Fusion adapter to this invocation's SensorService.

No old SensorService implementation is used. Patchelf edits dynamic metadata;
all existing executable sections, exported symbol addresses and dependency
order are checked before the candidate can join the display transaction.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess

from elftools.elf.elffile import ELFFile

from private_payload import verify_loader_relocations


SONAME = 'libop13fusionbootstrap.so'
LEGACY = 'libop13sensorbootstrap.so'


def inspect(raw):
    elf = ELFFile(io.BytesIO(raw))
    if elf.elfclass != 64 or elf['e_machine'] != 'EM_AARCH64':
        raise ValueError('Native Fusion requires ELF64 AArch64 SensorService')
    tags = list(elf.get_section_by_name('.dynamic').iter_tags())
    needed = [tag.needed for tag in tags if tag.entry.d_tag == 'DT_NEEDED']
    executable = {section.name: (section['sh_addr'], section.data())
                  for section in elf.iter_sections() if section['sh_flags'] & 4}
    exports = {(s.name, s['st_info']['type'], s['st_info']['bind'], s['st_other']['visibility']):
               (s['st_value'], s['st_size']) for s in elf.get_section_by_name('.dynsym').iter_symbols()
               if s['st_shndx'] != 'SHN_UNDEF'}
    notes = {s.name: s.data() for s in elf.iter_sections() if s['sh_type'] == 'SHT_NOTE'}
    return {'needed': needed, 'executable': executable, 'exports': exports, 'notes': notes,
            'loads': [dict(segment.header) for segment in elf.iter_segments() if segment['p_type'] == 'PT_LOAD']}


def stage_sensor_loader(stage, sensor, relative, work=None):
    work = Path(work or stage.output / 'native-fusion-loader')
    if any(path.is_symlink() for path in (work, *work.parents)):
        raise ValueError('Unsafe SensorService loader output')
    work.mkdir(parents=True, exist_ok=True)
    stage.target(relative)
    sensor = Path(sensor)
    raw = sensor.read_bytes()
    before = inspect(raw)
    if LEGACY in before['needed']:
        raise ValueError('Unreviewed legacy bootstrap dependency in current SensorService')
    if len(set(before['needed'])) != len(before['needed']):
        raise ValueError('Duplicate SensorService dependencies')
    candidate = work / 'libsensorservice.so'
    if candidate.exists():
        raise ValueError('Loader output must be fresh')
    candidate.write_bytes(raw)
    command = []
    if SONAME not in before['needed']:
        patcher = shutil.which('patchelf')
        if patcher is None:
            raise ValueError('Native Fusion loader requires patchelf')
        command = [patcher, '--page-size', '16384', '--add-needed', SONAME, str(candidate)]
        result = subprocess.run(command, text=True, encoding='utf-8', errors='replace', capture_output=True)
        stage.commands.append({'command': command, 'exit': result.returncode,
                               'stdout': result.stdout, 'stderr': result.stderr})
        if result.returncode:
            raise ValueError('SensorService dynamic patch failed: ' + result.stderr)
    after = inspect(candidate.read_bytes())
    relocation_report = verify_loader_relocations(sensor, candidate)
    if after['needed'].count(SONAME) != 1 or [name for name in after['needed'] if name != SONAME] != \
            [name for name in before['needed'] if name != SONAME]:
        raise ValueError('SensorService dependency order changed unexpectedly')
    for field in ('executable', 'exports', 'notes'):
        if before[field] != after[field]:
            raise ValueError('SensorService dynamic patch changed ' + field)
    for load in after['loads']:
        if load['p_flags'] & 3 == 3:
            raise ValueError('SensorService patch created a writable executable segment')
        if load['p_vaddr'] % 16384 != load['p_offset'] % 16384:
            raise ValueError('SensorService load is incompatible with 16 KiB pages')
    stage.file(relative, candidate, 'Add source-built official Fusion adapter to the current SensorService dependency graph')
    report = {'target': relative, 'status': 'already-present' if SONAME in before['needed'] else 'patched-current-input',
              'bootstrap_soname': SONAME, 'dependency_order_preserved': True,
              'executable_bytes_preserved': True, 'exported_symbol_addresses_preserved': True,
              'bti_pac_notes_preserved': True, 'device_operations': False, 'runtime_verified': False,
              'relocations': relocation_report,
              'candidate': str(candidate), 'command': command}
    (work / 'loader-result.json').write_text(json.dumps(report, indent=2) + '\n')
    return report
