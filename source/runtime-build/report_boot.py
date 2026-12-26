from pathlib import Path
import json
import os

TASK=Path('/mnt/e/MIO/OnePlus13-HyperOS4-work/isolated-research/rust-desktop-ui')
report={'schema':1,'boot_runs':[],'hashes_calculated':False,'rom_image_readback':False}
for name in ('boot-xz-whpx','boot-xz-tcg','boot-zstd-tcg'):
    directory=TASK/'runtime-build'/name
    serial=directory/'serial.log'
    if not serial.is_file():
        continue
    text=serial.read_text(encoding='utf-16' if serial.read_bytes().startswith(b'\xff\xfe') else 'utf-8',errors='replace')
    row={'name':name,'serial_log':str(serial),'host_result':None,'guest_report':None}
    if (directory/'host-result.json').is_file():
        row['host_result']=json.loads((directory/'host-result.json').read_text(encoding='utf-8-sig'))
    for line in text.splitlines():
        if line.startswith('OP13_RUNTIME_RESULT '):
            row['guest_report']=json.loads(line[len('OP13_RUNTIME_RESULT '):])
    disk=directory/'work.qcow2'
    if disk.is_file():
        info=disk.stat()
        row['work_disk_file_logical_bytes']=info.st_size
        row['work_disk_file_allocated_bytes']=info.st_blocks*512
    report['boot_runs'].append(row)
(TASK/'reports/runtime-boot-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps([{'name':row['name'],'ok':row['guest_report'].get('ok') if row['guest_report'] else None,'seconds':row['host_result'].get('seconds') if row['host_result'] else None,'qcow2_bytes':row.get('work_disk_file_logical_bytes'),'qcow2_allocated_bytes':row.get('work_disk_file_allocated_bytes')} for row in report['boot_runs']],ensure_ascii=False))
