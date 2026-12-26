#!/usr/bin/env python3
"""Install the freshly generated C17 payload into an unpacked ROM, using upstream helpers."""
from __future__ import annotations
import argparse
import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
# Final policy loads this file directly with importlib, without adding the
# camera directory to sys.path. Resolve the same local helper in both entrypoints.
_property_lists_spec = importlib.util.spec_from_file_location(
    'camera_c17_property_lists', HERE/'engine/property_lists.py')
_property_lists = importlib.util.module_from_spec(_property_lists_spec)
_property_lists_spec.loader.exec_module(_property_lists)
CAMERA_PACKAGE_LISTS = _property_lists.CAMERA_PACKAGE_LISTS
package_list_union = _property_lists.package_list_union

PARTS = ('system', 'system_ext', 'product', 'vendor', 'odm')
SAME_PROCESS = {
    'odm/lib64/libAlgoInterface.so', 'odm/lib64/libAlgoProcess.so',
    'odm/lib64/libmsnativefilter.so', 'odm/lib64/android.hardware.graphics.common-V7-ndk.so',
    'vendor/lib64/android.hardware.graphics.common-V7-ndk.so',
}


def safe_path(root: Path, relative: str) -> Path:
    rel = PurePosixPath(relative)
    if rel.is_absolute() or not rel.parts or any(x in ('.', '..') for x in rel.parts):
        raise ValueError('Unsafe relative path: ' + relative)
    result = root
    for part in rel.parts:
        result /= part
        if result.is_symlink():
            raise ValueError('Symlink in destination/source path: ' + str(result))
        if result != root / rel and result.exists() and not result.is_dir():
            raise ValueError('Parent is not a directory: ' + str(result))
    if not result.resolve().is_relative_to(root.resolve()):
        raise ValueError('Path escapes project: ' + str(result))
    return result


def props(text: str, strict: bool = False) -> dict[str, str]:
    result = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#') or line.startswith('import '):
            continue
        if '=' not in line:
            raise ValueError('Invalid property line: ' + str(number))
        key, value = (x.strip() for x in line.split('=', 1))
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', key):
            raise ValueError('Invalid property key: ' + key)
        if strict and key in result:
            raise ValueError('Duplicate source property: ' + key)
        result[key] = value
    return result


def mapped(name: str) -> str | None:
    if not name.startswith('system/'):
        return None
    rest = name.removeprefix('system/')
    if not rest:
        return None
    first = rest.split('/', 1)[0]
    return rest if first in PARTS[1:] else 'system/system/' + rest


def plan_camera_properties(project: Path, targets: list[str], wanted: dict[str, str]):
    # Match the generator's Xiaomi -> hardware -> existing -> recipe order.
    # Every target gets the same union so Android's partition load order cannot
    # discard packages declared by another current build.prop.
    order = {'system': 0, 'vendor': 1, 'odm': 2}
    ordered = sorted(targets, key=lambda rel: (order[rel.split('/', 1)[0]], rel))
    current = {rel: props(safe_path(project, rel).read_text()) for rel in ordered}
    effective = dict(wanted)
    audit = {}
    for key in CAMERA_PACKAGE_LISTS:
        if key not in wanted:
            continue
        sources = {rel: values[key] for rel, values in current.items() if key in values}
        effective[key] = package_list_union(*sources.values(), wanted[key])
        audit[key] = {'current': sources, 'recipe': wanted[key], 'installed': effective[key]}
    return effective, audit


def payload_fsconfig_entry(project: Path, rel: str, mode: str, lines, upstream) -> str:
    default = rel + ' 0 0 ' + mode
    if rel != 'system/system/bin/cameraserver' or not (project/rel).is_file():
        return default
    rows = [line for line in lines if upstream.metadata_key(line, 'fsconfig') == rel]
    if not rows or any(len(line.split()) < 4 for line in rows):
        raise ValueError('Missing/invalid current cameraserver fsconfig')
    if len({tuple(line.split()[1:]) for line in rows}) != 1:
        raise ValueError('Conflicting current cameraserver fsconfig')
    # This payload changes the existing executable's contents only. Retain all
    # original owner, mode and capability fields, including the factory shell gid.
    return rows[-1]


def context(rel: str, directory: bool) -> str:
    part = rel.split('/', 1)[0]
    if rel in SAME_PROCESS:
        return 'same_process_hal_file'
    if rel == 'system/system/bin/cameraserver':
        return 'cameraserver_exec'
    if part in ('vendor', 'odm'):
        return 'vendor_configs_file' if '/etc/' in rel or rel.endswith('/etc') else 'vendor_file'
    return 'system_lib_file' if not directory and rel.endswith('.so') else 'system_file'


def run_helper(port: Path, project: Path, script: str, *args) -> None:
    norm_args = [a.as_posix() if isinstance(a, Path) else str(a).replace('\\', '/') for a in args]
    subprocess.run(['bash', '-c', 'set -euo pipefail\nsource "$1/tools/tools.sh"\n'
                    'project_dir="$2"\nexport project_dir\n' + script,
                    'camera-c17', port.as_posix(), project.as_posix(), *norm_args], check=True)


def _same_file(left: Path, right: Path) -> bool:
    if not right.is_file() or right.is_symlink():
        return False
    if left.stat().st_size != right.stat().st_size:
        return False
    with left.open('rb') as a, right.open('rb') as b:
        while True:
            x = a.read(1024 * 1024)
            y = b.read(1024 * 1024)
            if x != y:
                return False
            if not x:
                return True


def _replace_file_if_different(source: Path, target: Path, mode: int | None = None) -> bool:
    if source.is_symlink() or not source.is_file():
        raise ValueError('Invalid source file: ' + str(source))
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Invalid destination file: ' + str(target))
    if _same_file(source, target):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.' + target.name + '.tmp.', dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(source, tmp_path)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return True


def _merge_prop_file(updates: dict[str, str], target: Path) -> None:
    if target.is_symlink() or not target.is_file():
        raise ValueError('Property target is not a regular file: ' + str(target))
    if not updates:
        raise ValueError('Empty property override set')
    clean = {}
    for k, v in updates.items():
        k = k.strip()
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', k):
            raise ValueError('Invalid property key: ' + k)
        clean[k] = v.strip()
    original = target.read_text(encoding='utf-8')
    written = set()
    out = []
    for raw_line in original.splitlines():
        cand = raw_line.lstrip()
        if cand.startswith('#'):
            cand = cand[1:].lstrip()
        eq = cand.find('=')
        key = cand[:eq].strip() if eq >= 0 else ''
        if key in clean:
            if key not in written:
                out.append(key + '=' + clean[key])
                written.add(key)
            continue
        out.append(raw_line)
    for k, v in clean.items():
        if k not in written:
            out.append(k + '=' + v)
    rendered = '\n'.join(out) + ('\n' if out else '')
    if rendered == original:
        return
    info = target.stat()
    fd, tmp_name = tempfile.mkstemp(prefix='.' + target.name + '.tmp.', dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(rendered)
        os.chmod(tmp_path, stat.S_IMODE(info.st_mode))
        if hasattr(os, 'chown'):
            os.chown(tmp_path, info.st_uid, info.st_gid)
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)


def _resolve_payload_dir(payload: Path, generation: dict, project: Path) -> Path | None:
    candidate = None
    if payload.is_dir():
        candidate = payload
    elif payload.is_file():
        with zipfile.ZipFile(payload) as archive:
            if archive.namelist() == ['.op13-payload-dir']:
                target = Path(archive.read('.op13-payload-dir').decode('utf-8').strip())
                declared = generation.get('payload_dir')
                if not declared or Path(declared).resolve(strict=True) != target.resolve(strict=True):
                    raise ValueError('Payload pointer directory does not match generation report')
                candidate = target
    if candidate is None:
        return None
    raw = Path(os.path.abspath(candidate))
    if any(p.is_symlink() for p in (raw, *raw.parents)):
        raise ValueError('Symlink in payload directory: ' + str(raw))
    resolved = raw.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError('Payload path is not a directory: ' + str(resolved))
    if resolved == project or resolved.is_relative_to(project) or project.is_relative_to(resolved):
        raise ValueError('Payload directory overlaps project: ' + str(resolved))
    return resolved


def plan_data_contexts(project, upstream):
    # Existing runtime labels are part of the current policy contract. A second
    # partition declaring the same /data regex with another type makes restorecon
    # depend on context load order, so reconcile exact paths across all sources.
    data_targets = {
        '/data/system/camera_rus(/.*)?': 'vendor_camera_data_file',
        '/data/vendor/camera_process(/.*)?': 'vendor_camera_data_file',
        '/data/vendor/cam_alog(/.*)?': 'vendor_camera_data_file',
        '/data/vendor/camera_rus(/.*)?': 'vendor_camera_data_file',
    }
    runtime_contexts = []
    for part in ['system/system','system_ext','product','vendor','odm']:
        folder = safe_path(project,part+'/etc/selinux')
        if folder.is_dir():
            for path in sorted(folder.glob('*file_contexts')):
                safe_path(project,path.relative_to(project).as_posix())
                if path.is_file():runtime_contexts.append(path)
    context_target = safe_path(project,'system/system/etc/selinux/plat_file_contexts')
    if context_target not in runtime_contexts:
        raise ValueError('Missing platform file contexts for native camera directories')
    def canonical(expression):
        return expression.replace('\\','')
    contexts_original = {p:p.read_text().splitlines() for p in runtime_contexts}
    context_outputs = {p:list(lines) for p,lines in contexts_original.items()}
    selected_labels = {}
    context_reconciliation = []
    for expression,default_type in data_targets.items():
        hits=[]
        for path,lines in contexts_original.items():
            for line in lines:
                fields=line.split()
                if fields and canonical(fields[0]) == canonical(expression):
                    if len(fields)!=2 or not re.fullmatch(r'u:object_r:[A-Za-z0-9_]+:s0',fields[1]):
                        raise ValueError('Unsupported camera data context: '+line)
                    hits.append((path,fields[1]))
        types={label for _,label in hits}
        if len(types)>1:
            raise ValueError('Conflicting current camera data labels: '+expression+' '+str(sorted(types)))
        label=next(iter(types)) if types else 'u:object_r:'+default_type+':s0'
        selected_labels[expression]=label.split(':')[2]
        owner=hits[0][0] if hits else context_target
        for path,lines in context_outputs.items():
            context_outputs[path]=[line for line in lines if not (
                line.split() and canonical(line.split()[0])==canonical(expression))]
        context_outputs[owner].append(expression+' '+label)
        context_reconciliation.append({'path':expression,'label':label,'owner':owner.relative_to(project).as_posix(),
                                       'existing_entries':len(hits)})
    for path,lines in context_outputs.items():
        context_outputs[path]=upstream.normalize_lines_for_write(path,lines,'contexts')
    return contexts_original, context_outputs, selected_labels, context_reconciliation


def reconcile_data_contexts(project, port, report=None):
    """Converge only four owned camera data expressions after source merges."""
    spec=importlib.util.spec_from_file_location('camera_final_metadata',port/'tools/partition_metadata.py')
    upstream=importlib.util.module_from_spec(spec);spec.loader.exec_module(upstream)
    originals,outputs,labels,rows=plan_data_contexts(project,upstream)
    changed=[]
    for path,lines in outputs.items():
        if lines!=originals[path]:
            upstream.write_lines(path,lines,'contexts',preserve_from=path)
            changed.append(path.relative_to(project).as_posix())
    result={'changed_paths':changed,'labels':labels,'entries':rows}
    if report:
        report.parent.mkdir(parents=True,exist_ok=True)
        report.write_text(json.dumps(result,indent=2)+'\n')
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--port', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--metadata', nargs=3, action='append', required=True, metavar=('PART', 'CONTEXTS', 'FSCONFIG'))
    parser.add_argument('--policy-output', type=Path, required=True)
    parser.add_argument('--state-output', type=Path, required=True)
    parser.add_argument('--payload', type=Path, required=True)
    parser.add_argument('--permission-source', type=Path, required=True)
    parser.add_argument('--generation-report', type=Path, required=True)
    args = parser.parse_args()
    permission_source = args.permission_source.resolve(strict=True)
    generation = json.loads(args.generation_report.read_text())
    if generation.get('status') != 'generated_from_current_sources' or generation.get('old_module_used') is not False:
        raise ValueError('Expected successful generation report from current ROM inputs')
    if Path(generation['project']).resolve() != args.project.resolve():
        raise ValueError('Generation report belongs to a different project')
    project = args.project.resolve(strict=True)
    port = args.port.resolve(strict=True)
    record = args.record.resolve()
    source = HERE / 'sources'
    for part in PARTS:
        if not safe_path(project, part).is_dir():
            raise ValueError('Missing final partition: ' + part)
    if not safe_path(project, 'system/system').is_dir():
        raise ValueError('Expected inner system/system directory')
    for name in ['camera.rule', 'rom-init-policy.cil', 'camera-c17.rc', 'camera-data-contexts.txt']:
        if not safe_path(source, name).is_file():
            raise ValueError('Missing required source: ' + name)
    for name in ['camera-default-permissions.xml', 'camera-privapp-permissions.xml', 'permission-inventory.json', 'grant-oplus-camera-permissions.sh']:
        if not safe_path(permission_source, name).is_file():
            raise ValueError('Missing generated permission source: ' + name)
    # Reuse the framework's existing camera reference stage; don't duplicate 381 allows.
    framework_rule = safe_path(port, 'devices/oneplus13/sources/rules/camera.rule')
    if not framework_rule.is_file():
        raise ValueError('Missing framework camera.rule dependency')
    existing_rules = set(line.strip() for line in framework_rule.read_text().splitlines())
    needed_rules = [line.strip() for line in (source/'camera.rule').read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith('#')]
    missing_rules = [line for line in needed_rules if line not in existing_rules]
    if missing_rules:
        raise ValueError('Framework camera.rule lacks ' + str(len(missing_rules)) + ' tested rules')
    prop_source = safe_path(source, 'camera.props')
    wanted = props(prop_source.read_text(), strict=True) if prop_source.is_file() else {}
    if not wanted:
        print('! WARN: Missing camera.props; skipping property substep', flush=True)
    metadata = {part: (Path(c), Path(f)) for part, c, f in args.metadata}
    if set(metadata) != set(PARTS) or len(args.metadata) != len(PARTS):
        raise ValueError('Exactly one metadata pair per final partition is required')
    for pair in metadata.values():
        for path in pair:
            safe_path(project, path.relative_to(project).as_posix())
            if not path.is_file():
                raise ValueError('Missing metadata: ' + str(path))
    for path in [args.policy_output, args.state_output]:
        safe_path(project, path.relative_to(project).as_posix())
    module_spec = importlib.util.spec_from_file_location('upstream_metadata', port/'tools/partition_metadata.py')
    upstream = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(upstream)
    vendor_prop = project/'vendor/build.prop'
    if vendor_prop.is_file() and props(vendor_prop.read_text()).get('ro.board.platform') != 'sun':
        raise ValueError('This C17 payload requires the sun platform')
    prop_targets = []
    if wanted:
        for part_root in ['vendor', 'system/system', 'odm']:
            found = []
            for suffix in ['build.prop', 'etc/build.prop']:
                rel = part_root + '/' + suffix
                path = safe_path(project, rel)
                if path.exists():
                    if not path.is_file():
                        raise ValueError('Property path is not a regular file: ' + rel)
                    props(path.read_text())
                    # Do not silently accept ambiguity for the properties being installed.
                    seen = set()
                    for line in path.read_text().splitlines():
                        if '=' not in line or line.lstrip().startswith('#'):
                            continue
                        key = line.split('=', 1)[0].strip()
                        if key in wanted and key in seen:
                            raise ValueError('Duplicate managed target property: ' + rel + ': ' + key)
                        seen.add(key)
                    found.append(rel)
            if not found:
                print('! WARN: No build.prop in ' + part_root + '; skipping that property target', flush=True)
            prop_targets.extend(found)
    effective_props, property_union = plan_camera_properties(project, prop_targets, wanted)
    contexts_original, context_outputs, selected_labels, context_reconciliation = plan_data_contexts(project, upstream)
    init_policy=(source/'rom-init-policy.cil').read_text()
    # Substitute the source's single static init directory allow with the labels
    # actually selected above. Other policy source statements remain unchanged.
    directory_rule=re.compile(r'(?m)^\(allow init vendor_camera_data_file \(dir \(.*\)\)\)\s*$')
    if len(directory_rule.findall(init_policy))!=1:
        raise ValueError('Native init policy directory rule is not unique')
    generated_rules='\n'.join('(allow init '+label+
        ' (dir (create getattr open read search write add_name setattr relabelfrom relabelto)))'
        for label in sorted(set(selected_labels.values())))
    init_policy=directory_rule.sub(lambda _:generated_rules,init_policy)
    records = []
    payload_dir = _resolve_payload_dir(args.payload, generation, project)
    expected = {row['path']: row for row in generation['files']}
    with tempfile.TemporaryDirectory(prefix='op13-camera-stage-') as temp:
        temp = Path(temp)
        files = {}
        directories = set()
        if payload_dir is not None:
            names = []
            for root_dir, subdirs, filenames in os.walk(payload_dir, followlinks=False):
                root_path = Path(root_dir)
                for dirname in subdirs:
                    if (root_path / dirname).is_symlink():
                        raise ValueError('Unexpected payload symlink: ' + str(root_path / dirname))
                for filename in filenames:
                    entry_path = root_path / filename
                    if entry_path.is_symlink() or not entry_path.is_file():
                        raise ValueError('Unexpected payload entry: ' + str(entry_path))
                    names.append(entry_path.relative_to(payload_dir).as_posix())
            names.sort()
            if set(names) != set(expected):
                raise ValueError('Payload file set does not match generation report')
            for name in names:
                src = payload_dir / name
                rel = mapped(name)
                if src.stat().st_size != expected[name]['bytes'] or rel is None:
                    raise ValueError('Invalid generated payload entry: ' + name)
                target = safe_path(project, rel)
                if target.exists() and not target.is_file():
                    raise ValueError('Expected regular file: ' + rel)
                files[rel] = src
        else:
            with zipfile.ZipFile(args.payload) as archive:
                names = archive.namelist()
                if len(names) != len(set(names)):
                    raise ValueError('Duplicate ZIP paths')
                if set(names) != set(expected):
                    raise ValueError('Payload file set does not match generation report')
                for info in archive.infolist():
                    if info.file_size != expected[info.filename]['bytes'] or mapped(info.filename) is None:
                        raise ValueError('Invalid generated payload entry: ' + info.filename)
                for info in archive.infolist():
                    rel = mapped(info.filename.rstrip('/'))
                    if rel is None:
                        continue
                    target = safe_path(project, rel)
                    if stat.S_ISLNK(info.external_attr >> 16):
                        raise ValueError('Unexpected ZIP symlink: ' + info.filename)
                    if info.is_dir():
                        if target.exists() and not target.is_dir():
                            raise ValueError('Expected directory: ' + rel)
                        directories.add(rel)
                        continue
                    if target.exists() and not target.is_file():
                        raise ValueError('Expected regular file: ' + rel)
                    staged = safe_path(temp, rel)
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    staged.write_bytes(archive.read(info))
                    staged.chmod(0o755 if rel == 'system/system/bin/cameraserver' else 0o644)
                    files[rel] = staged
        payload_paths = set(files)
        managed = set(json.loads((permission_source/'permission-inventory.json').read_text()))
        permission_changes = []
        # AOSP merges exception entries across files in directory order. Remove old
        # entries for these packages so later fixed=false cannot undo our media grants.
        candidates = {rel for rel in files if rel.startswith(('system_ext/etc/default-permissions/', 'system_ext/etc/permissions/')) and rel.endswith('.xml')}
        default_folders = [root + '/etc/default-permissions' for root in ['system/system', 'system_ext', 'product', 'vendor', 'odm']]
        for folder in default_folders + ['system_ext/etc/permissions']:
            safe_path(project, folder)
            if (project/folder).is_dir():
                candidates.update(p.relative_to(project).as_posix() for p in (project/folder).glob('*.xml'))
        candidates.difference_update({'system_ext/etc/default-permissions/camera-c17-default-permissions.xml', 'system_ext/etc/permissions/camera-c17-privapp-permissions.xml'})
        for rel in sorted(candidates):
            target = safe_path(project, rel)
            original = files[rel].read_bytes() if rel in files else target.read_bytes()
            if not any(package.encode() in original for package in managed):
                continue
            xml = ET.fromstring(original)
            tag = 'exception' if '/default-permissions/' in rel else 'privapp-permissions'
            remove = [node for node in xml if node.tag == tag and node.get('package') in managed]
            if not remove:
                continue
            for node in remove:
                xml.remove(node)
            ET.indent(xml, space='    ')
            staged = safe_path(temp, rel)
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(ET.tostring(xml, encoding='utf-8', xml_declaration=True)+b'\n')
            staged.chmod(0o644)
            files[rel] = staged
            permission_changes.append(rel)
        extras = {
            'system_ext/etc/default-permissions/camera-c17-default-permissions.xml': permission_source/'camera-default-permissions.xml',
            'system_ext/etc/permissions/camera-c17-privapp-permissions.xml': permission_source/'camera-privapp-permissions.xml',
            'system/system/etc/init/camera-c17.rc': source/'camera-c17.rc',
            'system/system/etc/camera-c17/grant-oplus-camera-permissions.sh': permission_source/'grant-oplus-camera-permissions.sh',
        }
        for rel, path in extras.items():
            target = safe_path(project, rel)
            if target.exists() and not target.is_file():
                raise ValueError('Expected regular file: ' + rel)
            files[rel] = path
        for rel in files:
            parent = PurePosixPath(rel).parent
            while str(parent) != '.' and str(parent) not in PARTS:
                directories.add(str(parent))
                parent = parent.parent
        for rel in directories:
            target = safe_path(project, rel)
            if target.exists() and not target.is_dir():
                raise ValueError('Expected directory: ' + rel)
        # Preflight metadata output in memory through the repository implementation.
        patches = {}
        for part in PARTS:
            cpath, fpath = metadata[part]
            current_fsconfig = upstream.read_lines(fpath)
            cpatch, fpatch = [], []
            for rel in sorted(directories | set(files)):
                if rel.split('/', 1)[0] != part:
                    continue
                directory = rel in directories
                # Existing parent directories retain their permissions/labels.
                if directory and (project/rel).exists():
                    continue
                mode = '0755' if directory or rel == 'system/system/bin/cameraserver' else '0644'
                cpatch.append('/' + re.escape(rel) + ' u:object_r:' + context(rel, directory) + ':s0')
                fpatch.append(payload_fsconfig_entry(project, rel, mode, current_fsconfig, upstream))
            for kind, target, patch in [('contexts', cpath, cpatch), ('fsconfig', fpath, fpatch)]:
                merged = upstream.merge_metadata(patch, upstream.read_lines(target), kind)
                upstream.normalize_lines_for_write(target, merged, kind)
                patches[(part, kind)] = merged
        # Preflight passed: all operations below are confined to the explicit project/record.
        record.mkdir(parents=True, exist_ok=True)
        for rel in sorted(directories):
            (project / rel).mkdir(parents=True, exist_ok=True)
        def _copy_one(item):
            rel, src = item
            mode = 0o755 if rel == 'system/system/bin/cameraserver' else 0o644
            _replace_file_if_different(src, project / rel, mode=mode)
        copy_workers = min(8, max(2, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=copy_workers) as pool:
            list(pool.map(_copy_one, sorted(files.items())))
        for (part, kind), lines in patches.items():
            target = metadata[part][0 if kind == 'contexts' else 1]
            upstream.write_lines(target, lines, kind, preserve_from=target)
        for path,lines in context_outputs.items():
            if lines!=contexts_original[path]:
                upstream.write_lines(path,lines,'contexts',preserve_from=path)
        for rel in prop_targets:
            before = props((project/rel).read_text())
            _merge_prop_file(effective_props, project/rel)
            after = props((project/rel).read_text())
            if any(after.get(k) != v for k, v in effective_props.items()):
                raise ValueError('Property verification failed: ' + rel)
            records.append({'file':rel,'updated':{k:{'old':before.get(k),'new':v} for k,v in effective_props.items() if before.get(k)!=v}})
        combined_policy = temp/'camera-policy.cil'
        combined_policy.write_text(init_policy)
        _replace_file_if_different(combined_policy, args.policy_output)
        state = {
            'status':'payload_and_properties_applied_policy_merge_required',
            'module':'devices/oneplus13/camera_c17','version':'0.4.3-c17-autopatch-v2',
            'project':str(project),'payload_files':len(payload_paths | set(extras)),'payload_paths':sorted(payload_paths | set(extras)),
            'property_files':prop_targets,'property_count_per_file':len(wanted),
            'generation_status':generation['status'],
            'old_module_used':False,
            'metadata_synchronized':True,'policy_fragment':str(args.policy_output),
            'permission_packages':sorted(managed),
            'camera_policy_source':'devices/oneplus13/sources/rules/camera.rule',
            'camera_rules_reused':len(needed_rules),
            'permissions':'Native fixed media grants and requested privileged grants; special AppOps are not runtime XML permissions',
            'policy_compiled':False,'device_modified':False,'image_built':False,
            'automatic_backups_created':False,
            'runtime_note':'Magisk test3 user-confirmed including HDR; native ROM init integration still needs boot verification',
        }
        staged_state = temp/'state.json'
        staged_state.write_text(json.dumps(state,indent=2)+'\n')
        _replace_file_if_different(staged_state, args.state_output)
        (record/'result.json').write_text(json.dumps(state,indent=2)+'\n')
        (record/'data-context-reconciliation.json').write_text(json.dumps(context_reconciliation,indent=2)+'\n')
        (record/'permission-consolidation.json').write_text(json.dumps(permission_changes,indent=2)+'\n')
        (record/'property-changes.json').write_text(json.dumps(records,indent=2)+'\n')
        (record/'property-list-union.json').write_text(json.dumps(property_union,indent=2)+'\n')
        (record/'file-map.json').write_text(json.dumps({n:mapped(n) for n in names if n.startswith('system/') and not n.endswith('/')},indent=2)+'\n')
        print('Applied',len(files),'files;',len(wanted),'properties in',len(prop_targets),'build.prop files.',flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        print('! C17 camera installation failed: '+str(exc),file=sys.stderr)
        raise SystemExit(1)
