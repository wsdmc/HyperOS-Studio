#!/usr/bin/env python3
"""Generate native grants from the selected framework and actual packaged APKs."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

PACKAGES = {'com.oplus.stdid', 'com.coloros.video', 'com.oplus.camera',
            'com.oplus.aiunit', 'com.oplus.appplatform', 'com.oneplus.gallery'}
FIXED = {'CAMERA', 'RECORD_AUDIO', 'READ_MEDIA_IMAGES', 'READ_MEDIA_VIDEO',
         'READ_MEDIA_AUDIO', 'READ_MEDIA_VISUAL_USER_SELECTED', 'ACCESS_MEDIA_LOCATION',
         'READ_EXTERNAL_STORAGE', 'WRITE_EXTERNAL_STORAGE'}
OPS = {'MANAGE_EXTERNAL_STORAGE', 'WRITE_SETTINGS', 'SYSTEM_ALERT_WINDOW',
       'SCHEDULE_EXACT_ALARM', 'TURN_SCREEN_ON'}


def framework_permissions(text):
    result = {}
    for chunk in re.split(r'(?m)^      E: ', text):
        if not chunk.startswith('permission ('):
            continue
        name = re.search(r':name\([^)]*\)="([^"]+)"', chunk)
        level = re.search(r':protectionLevel\([^)]*\)=(0x[0-9a-fA-F]+)', chunk)
        if not name:
            raise ValueError('Unrecognized framework permission name')
        result[name[1]] = int(level[1], 16) if level else 0
    if len(result) < 100:
        raise ValueError('Framework permission parser found too few declarations')
    return result


def requested_permissions(text, sdk):
    package = re.search(r'^package: ([A-Za-z0-9_.]+)$', text, re.M)
    if not package:
        raise ValueError('APK package name not found')
    active, expired = set(), []
    for line in text.splitlines():
        if not line.startswith('uses-permission'):
            continue
        name = re.search(r"name='([^']+)'", line)
        maximum = re.search(r"maxSdkVersion='(\d+)'", line)
        if not name or not re.fullmatch(r'[A-Za-z0-9_.]+', name[1]):
            raise ValueError('Unrecognized APK uses-permission: ' + line)
        if maximum and sdk > int(maximum[1]):
            expired.append(name[1])
        else:
            active.add(name[1])
    return package[1], sorted(active), sorted(expired)


def classify(requests, levels):
    result = {'runtime': {}, 'privileged': [], 'special': {},
              'not_in_target_framework': [], 'other_requested': []}
    for name in requests:
        if name not in levels:
            result['not_in_target_framework'].append(name)
            continue
        level = levels[name]
        if level & 15 == 1:
            result['runtime'][name] = {'fixed': name.removeprefix('android.permission.') in FIXED,
                                       'protection': hex(level)}
        elif level & 15 == 2 and level & 0x10:
            result['privileged'].append(name)
        else:
            result['other_requested'].append({'name': name, 'protection': hex(level)})
        if level & 0x40:
            result['special'][name] = hex(level)
    return result


def write_xml(root, path):
    ET.indent(root, space='    ')
    path.write_bytes(ET.tostring(root, encoding='utf-8', xml_declaration=True) + b'\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ['framework', 'payload-dir', 'system-prop', 'aapt2', 'output']:
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    match = re.search(r'^ro.build.version.sdk=(\d+)\s*$', a.system_prop.read_text(), re.M)
    if not match:
        raise ValueError('Missing target SDK in selected system build.prop')
    sdk = int(match[1])
    def dump(*args):
        return subprocess.run([str(a.aapt2), 'dump', *map(str,args)], check=True,
                              capture_output=True, text=True, encoding='utf-8', errors='replace').stdout
    manifest = dump('xmltree', a.framework, '--file', 'AndroidManifest.xml')
    levels = framework_permissions(manifest)
    inventory = {}
    for apk in sorted(a.payload_dir.rglob('*.apk')):
        package, requests, expired = requested_permissions(dump('permissions', apk), sdk)
        if package not in PACKAGES:
            continue
        if package in inventory:
            raise ValueError('Duplicate packaged application: ' + package)
        if '/system_ext/priv-app/' not in apk.as_posix():
            raise ValueError('Managed app is not in system_ext/priv-app: ' + package)
        inventory[package] = dict(classify(requests, levels), apk=str(apk.relative_to(a.payload_dir)),
                                  skipped_max_sdk=expired)
    if set(inventory) != PACKAGES:
        raise ValueError('Missing managed APKs: ' + str(PACKAGES-set(inventory)))
    defaults, privileged = ET.Element('exceptions'), ET.Element('permissions')
    shell = ['#!/system/bin/sh',
             '# Generated from actual APK requests and this target framework.',
             '# Native XML provides defaults; boot fallback handles existing users and AppOps.',
             'USER_ID="${1:-0}"', 'case "$USER_ID" in *[!0-9]*|\'\') exit 2 ;; esac', '']
    shell.extend([
        'grant_failures=0',
        'grant_camera_permission() {',
        '    grant_package="$1"; shift',
        '    if ! "$@" >/dev/null 2>&1; then',
        '        grant_failures=$((grant_failures + 1))',
        '        /system/bin/log -t CameraC17Permissions "grant failed: user=$USER_ID package=$grant_package command=$*"',
        '    fi',
        '}', ''])
    for package, row in sorted(inventory.items()):
        default = ET.SubElement(defaults, 'exception', {'package':package})
        priv = ET.SubElement(privileged, 'privapp-permissions', {'package':package})
        commands = []
        for name, flags in row['runtime'].items():
            ET.SubElement(default, 'permission', {'name':name, 'fixed':str(flags['fixed']).lower()})
            commands.append('/system/bin/pm grant --user "$USER_ID" ' + package + ' ' + name)
        for name in row['privileged']:
            ET.SubElement(priv, 'permission', {'name':name})
        for name in row['special']:
            operation = name.removeprefix('android.permission.')
            if operation not in OPS:
                continue
            if levels[name] & 0x20:
                commands.append('/system/bin/pm grant --user "$USER_ID" ' + package + ' ' + name)
            commands.append('/system/bin/cmd appops set --user "$USER_ID" ' + package + ' ' + operation + ' allow')
        if commands:
            shell.append('if /system/bin/pm path ' + package + ' >/dev/null 2>&1; then')
            shell.extend('    grant_camera_permission ' + package + ' ' + command for command in commands)
            shell.extend(['fi', ''])
    shell.extend(['[ "$grant_failures" -eq 0 ]', 'exit $?'])
    write_xml(defaults, a.output/'camera-default-permissions.xml')
    write_xml(privileged, a.output/'camera-privapp-permissions.xml')
    (a.output/'grant-oplus-camera-permissions.sh').write_text('\n'.join(shell)+'\n')
    (a.output/'permission-inventory.json').write_text(json.dumps(inventory, indent=2)+'\n')
    (a.output/'permission-inputs.json').write_text(json.dumps({
        'framework':str(a.framework), 'sdk':sdk, 'framework_permission_count':len(levels),
        'aapt2':str(a.aapt2), 'packages':sorted(inventory)}, indent=2)+'\n')
    print('Generated native grants for',len(inventory),'packages on SDK',sdk,flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        print('! Permission generation failed: '+str(e),file=sys.stderr)
        raise SystemExit(1)
