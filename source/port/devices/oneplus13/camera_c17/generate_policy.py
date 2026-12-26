#!/usr/bin/env python3
"""Emit native-init policy from the current camera data path labels."""
import argparse,re,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
EXPRESSIONS=['/data/system/camera_rus(/.*)?','/data/vendor/camera_process(/.*)?',
             '/data/vendor/cam_alog(/.*)?','/data/vendor/camera_rus(/.*)?']
def generate(project):
    types=set();labels={}
    for part in ['system/system','system_ext','product','vendor','odm']:
        folder=project/part/'etc/selinux'
        for path in folder.glob('*.cil'):
            if path.is_symlink():raise ValueError('Symlink policy source: '+str(path))
            types.update(re.findall(r'\(type\s+([A-Za-z0-9_]+)\s*\)',path.read_text()))
        for path in folder.glob('*file_contexts'):
            if path.is_symlink():raise ValueError('Symlink context source: '+str(path))
            for line in path.read_text().splitlines():
                fields=line.split()
                if fields and fields[0].replace('\\','') in EXPRESSIONS:
                    expression=fields[0].replace('\\','')
                    if len(fields)!=2 or not re.fullmatch(r'u:object_r:[A-Za-z0-9_]+:s0',fields[1]):
                        raise ValueError('Unrecognized camera label: '+line)
                    if expression in labels:raise ValueError('Duplicate runtime camera context: '+expression)
                    labels[expression]=fields[1].split(':')[2]
    if set(labels)!=set(EXPRESSIONS):raise ValueError('Missing native camera data path labels')
    if not set(labels.values())<=types:raise ValueError('Camera context type absent in current split policy')
    source=(HERE/'sources/rom-init-policy.cil').read_text()
    rule=re.compile(r'(?m)^\(allow init vendor_camera_data_file \(dir \(.*\)\)\)\s*$')
    if len(rule.findall(source))!=1:raise ValueError('Native camera init rule not unique')
    generated='\n'.join('(allow init '+label+' (dir (create getattr open read search write add_name setattr relabelfrom relabelto)))'
                        for label in sorted(set(labels.values())))
    return rule.sub(lambda _:generated,source)
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:args.output.write_text(generate(args.project.resolve(strict=True)))
    except (OSError,ValueError) as exc:
        print('Camera native-init policy: '+str(exc),file=sys.stderr);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
