"""Prepare one display transaction using current framework paths and metadata APIs."""
import difflib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys

from configuration import PROPS, features, property_rows, service_rc, stc


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


def regular(path, missing=False):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Symlink input/output is not supported: ' + str(path))
    if any(p.exists() and not p.is_dir() for p in path.parents):
        raise ValueError('Existing parent must be a directory: ' + str(path))
    if path.exists() and not path.is_file():
        raise ValueError('Expected regular file: ' + str(path))
    if not missing and not path.is_file():
        raise ValueError('Missing file: ' + str(path))
    return path


def stamp(path):
    if not path.exists():
        return None
    s = path.stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode, s.st_uid, s.st_gid]


class Stage:
    def __init__(self, project, port, output):
        self.project, self.port, self.output = map(Path, (project, port, output))
        self.files = {}
        self.inputs = {}
        self.external_inputs = {}
        self.warnings = []
        self.commands = []
        self.deletions = []
        self.compiled_inventory = {}
        self.meta = module('display_partition_metadata', port / 'tools/partition_metadata.py')
        self.system = 'system/system' if (project / 'system/system').is_dir() else 'system'
        self.metadata = self.resolve_metadata()
        self.metadata_pending = {}

    def target(self, relative):
        p = PurePosixPath(relative)
        if p.is_absolute() or '..' in p.parts or '\\' in relative or any(c.isspace() for c in relative):
            raise ValueError('Unsafe project relative path: ' + relative)
        path = self.project / relative
        if not path.resolve().is_relative_to(self.project):
            raise ValueError('Target outside project')
        regular(path, missing=True)
        self.inputs.setdefault(relative, stamp(path))
        return path

    def observe_external(self, path):
        path = regular(Path(path).absolute())
        self.external_inputs.setdefault(path, stamp(path))
        return path

    def resolve_metadata(self):
        script = ('source "$1/tools/tools.sh"\nproject_dir="$2"\n_load_config_profile "$project_dir"\n'
                  'for p in system system_ext product vendor odm mi_vendor; do\n'
                  'printf "%s\\t%s\\t%s\\n" "$p" "$(get_part_contexts_path "$p")" "$(get_part_fsconfig_path "$p")"\n'
                  'done\n')
        _bp = (lambda p: Path(p).as_posix()) if os.name == 'nt' else str
        result = subprocess.run(['bash', '-c', script, 'display-metadata', _bp(self.port), _bp(self.project)],
                                check=True, capture_output=True, text=True, encoding='utf-8', errors='replace')
        out = {}
        for line in result.stdout.splitlines():
            fields = line.split('\t')
            if len(fields) != 3:
                raise ValueError('Unexpected framework metadata response: ' + line)
            out[fields[0]] = {'contexts': Path(fields[1]), 'fsconfig': Path(fields[2])}
        return out

    def metadata_path(self, part, kind):
        path = self.metadata[part][kind]
        regular(path)
        if not path.resolve().is_relative_to(self.project):
            raise ValueError('Framework metadata must stay within project')
        self.target(path.relative_to(self.project).as_posix())
        return path

    def merge_metadata(self, part, kind, lines):
        path = self.metadata_path(part, kind)
        old = self.metadata_pending.get(path, self.meta.read_lines(path))
        self.metadata_pending[path] = self.meta.merge_metadata(lines, old, kind)

    def file(self, relative, data, reason, mode=None, uid=None, gid=None):
        target = self.target(relative)
        current = target.stat() if target.exists() else None
        candidate = self.output / 'files' / relative
        candidate.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, Path):
            regular(data)
            shutil.copyfile(data, candidate)
        else:
            candidate.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        self.files[relative] = {
            'target': relative, 'candidate': str(candidate), 'reason': reason,
            'mode': mode if mode is not None else (current.st_mode & 0o7777 if current else 0o644),
            'uid': uid if uid is not None else (current.st_uid if current else 0),
            'gid': gid if gid is not None else (current.st_gid if current else 0),
        }

    def text(self, relative, transform, reason):
        path = self.target(relative)
        if not path.exists():
            self.warnings.append('缺少 ' + relative + '；跳过该配置步骤')
            return False
        before = path.read_bytes().decode('utf-8')
        after = transform(before)
        self.file(relative, after, reason)
        if before != after:
            report = self.output / 'patches' / (relative.replace('/', '__') + '.patch')
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                              fromfile=relative, tofile=relative)), encoding='utf-8')
        return True

    def framework(self, script, *args):
        _bp = (lambda p: Path(p).as_posix()) if os.name == 'nt' else str
        def _norm(a):
            if os.name == 'nt':
                if isinstance(a, Path):
                    return a.as_posix()
                if isinstance(a, str) and '\\' in a and re.match(r'^[A-Za-z]:\\', a):
                    return a.replace('\\', '/')
            return str(a)
        result = subprocess.run(['bash', '-c', 'set -euo pipefail\nsource "$1/tools/tools.sh"\n' + script,
                                 'display-stage', _bp(self.port), *map(_norm, args)],
                                capture_output=True, text=True, encoding='utf-8', errors='replace')
        self.commands.append({'framework_script': script, 'exit': result.returncode,
                              'stdout': result.stdout, 'stderr': result.stderr})
        if result.returncode:
            raise ValueError(result.stderr or result.stdout or 'Framework stage failed')

    def properties(self, color_props):
        # Fix every existing declaration; add canonical defaults only to system build.prop.
        canonical = self.system + '/build.prop'
        existing = []
        for part in (self.system, 'system_ext', 'product', 'vendor', 'odm'):
            for rel in (part + '/build.prop', part + '/etc/build.prop'):
                target = self.target(rel)
                if target.exists():
                    existing.append(rel)
        for rel in existing:
            selected = dict(PROPS) if rel == canonical else {
                k: PROPS[k] for k in property_rows((self.project / rel).read_text(), PROPS)}
            # Check duplicates before using the framework merge (which intentionally deduplicates).
            property_rows((self.project / rel).read_text(), PROPS)
            if not selected:
                continue
            prop = self.output / ('props-' + rel.replace('/', '_'))
            prop.write_text(''.join(k + '=' + v + '\n' for k, v in selected.items()))
            self.file(rel, self.project / rel, 'Display host enabled, privacy unavailable, three-state dimming owns PWM')
            self.framework('merge_prop_file "$2" "$3"\n', prop, self.files[rel]['candidate'])
        if canonical not in existing:
            self.warnings.append('缺少 system build.prop；跳过新增显示启动属性')
        if color_props is None or not color_props.exists():
            self.warnings.append('色温能力 props 未提供；跳过色温属性步骤')
        elif 'vendor/build.prop' not in existing:
            self.warnings.append('缺少 vendor/build.prop；跳过色温属性步骤')
        else:
            regular(color_props)
            all_keys = {line.split('=', 1)[0].strip() for line in color_props.read_text().splitlines()
                        if line.strip() and not line.lstrip().startswith('#')}
            if all_keys - {'ro.vendor.colorpick_adjust', 'ro.vendor.all_modes.colorpick_adjust'}:
                raise ValueError('Color profile contains unrelated properties')
            rows = property_rows(color_props.read_text(), {'ro.vendor.colorpick_adjust', 'ro.vendor.all_modes.colorpick_adjust'})
            expected = {'ro.vendor.colorpick_adjust': 'true', 'ro.vendor.all_modes.colorpick_adjust': 'true'}
            if rows != expected:
                raise ValueError('Color props must explicitly contain both true capabilities')
            rel = 'vendor/build.prop'
            property_rows((self.project / rel).read_text(), expected)
            if rel not in self.files:
                self.file(rel, self.project / rel, 'Enable manual color-temperature UI')
            self.framework('merge_prop_file "$2" "$3"\n', color_props, self.files[rel]['candidate'])

    def runtime_metadata(self, relative, context, mode=0o644):
        part, inner = relative.split('/', 1)
        self.merge_metadata(part, 'fsconfig', [f'{relative} 0 0 {mode:04o}'])
        self.merge_metadata(part, 'contexts', ['/' + re.escape(relative).replace('/', '/') + ' ' + context])
        # Ensure directories for genuinely new paths have explicit metadata too.
        directory = PurePosixPath(inner).parent
        while str(directory) != '.':
            rel = part + '/' + directory.as_posix()
            if not (self.project / rel).exists():
                self.merge_metadata(part, 'fsconfig', [f'{rel} 0 0 0755'])
                label = 'u:object_r:system_file:s0' if part == 'system' else 'u:object_r:vendor_file:s0'
                self.merge_metadata(part, 'contexts', ['/' + re.escape(rel) + ' ' + label])
            directory = directory.parent

    def migrate_aidl(self, feature_dir):
        manifest = feature_dir / 'config/mi_vendor_sources.tsv'
        paths = self.meta.parse_manifest(manifest)
        migrated = []
        for rel in paths:
            target = self.target('vendor/' + rel)
            if target.exists():
                continue
            source = self.target('mi_vendor/' + rel)
            regular(source)
            for kind in ('contexts', 'fsconfig'):
                source_metadata = self.metadata_path('mi_vendor', kind)
                prefix = '/' if kind == 'contexts' else ''
                lines = self.meta.translate_manifest(self.meta.read_lines(source_metadata), [rel], kind,
                                                     prefix + 'mi_vendor', prefix + 'vendor')
                self.merge_metadata('vendor', kind, lines)
                if kind == 'fsconfig':
                    fields = lines[0].split()
                    uid, gid, mode = int(fields[1]), int(fields[2]), int(fields[3], 8)
            data = service_rc(source.read_bytes().decode('utf-8')) if rel.endswith('.rc') else source
            self.file('vendor/' + rel, data, 'Migrate missing current Xiaomi AIDL interface', mode, uid, gid)
            parent = PurePosixPath(rel).parent
            while str(parent) != '.':
                if not (self.project / 'vendor' / parent).exists():
                    for kind in ('contexts', 'fsconfig'):
                        source_metadata = self.metadata_path('mi_vendor', kind)
                        prefix = '/' if kind == 'contexts' else ''
                        entries = self.meta.translate_manifest(self.meta.read_lines(source_metadata),
                            [parent.as_posix()], kind, prefix + 'mi_vendor', prefix + 'vendor')
                        self.merge_metadata('vendor', kind, entries)
                parent = parent.parent
            migrated.append(rel)
        rc = 'vendor/etc/init/vendor.xiaomi.hardware.displayfeature_aidl-service.rc'
        if rc not in self.files:
            self.text(rc, service_rc, 'Retain AIDL service; remove Xiaomi-only node commands')
        return migrated

    def contexts(self, feature_dir):
        lines = [l for l in (feature_dir / 'config/file_context_overrides.tsv').read_text().splitlines()
                 if l.strip() and not l.startswith('#')]
        for part in ('vendor', 'odm'):
            subset = [l for l in lines if l.startswith('/' + part + '/')]
            self.merge_metadata(part, 'contexts', subset)
            candidates = [part + '/etc/selinux/' + part + '_file_contexts']
            if part == 'odm' and (self.project / 'odm/etc/selinux/precompiled_file_contexts').exists():
                candidates.append('odm/etc/selinux/precompiled_file_contexts')
            for rel in candidates:
                path = self.target(rel)
                if not path.exists():
                    if rel != 'odm/etc/selinux/odm_file_contexts':
                        raise ValueError('Missing runtime contexts: ' + rel)
                    before = []
                else:
                    before = self.meta.read_lines(path)
                merged = self.meta.merge_metadata(subset, before, 'contexts')
                self.file(rel, '\n'.join(merged) + '\n', 'Display executable/library SELinux labels')
                if not path.exists():
                    self.runtime_metadata(rel, 'u:object_r:file_contexts_file:s0')
        service_lines = (feature_dir / 'config/service_context_overrides.tsv').read_text().splitlines()
        for rel in ('vendor/etc/selinux/vendor_service_contexts', 'odm/etc/selinux/precompiled_service_contexts'):
            path = self.target(rel)
            regular(path)
            merged = self.meta.merge_metadata(service_lines, self.meta.read_lines(path), 'contexts')
            self.file(rel, '\n'.join(merged) + '\n', 'Current AIDL service uses existing display color domain')

    def finish_metadata(self):
        for path, lines in self.metadata_pending.items():
            relative = path.relative_to(self.project).as_posix()
            self.file(relative, '\n'.join(lines) + '\n', 'Framework partition metadata merge')

    def compiled_carrier_paths(self, relative):
        """Collect this carrier's current companions without changing plans."""
        carrier = PurePosixPath(relative)
        target = self.project / carrier
        regular(target, missing=True)
        paths = [target.with_name(target.name + suffix) for suffix in
                 ('.fsv_meta', '.prof', '.prof.fsv_meta', '.bprof', '.bprof.fsv_meta')]
        folder = self.project / carrier.parent / 'oat'
        if folder.exists() or folder.is_symlink():
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError('Invalid carrier compilation directory: ' + str(folder))
            for path in sorted(folder.rglob('*')):
                if path.is_symlink():
                    raise ValueError('Symlink in carrier compiled artifacts: ' + str(path))
                # APK oat directories belong to that package. Framework oat
                # directories are shared; keep every other JAR's artifacts.
                jar_companion = (path.name.startswith(carrier.stem + '.') and
                                 (path.name.endswith('.fsv_meta') or
                                  path.suffix in ('.odex', '.vdex', '.art', '.prof', '.bprof')))
                if path.is_file() and (carrier.suffix == '.apk' or jar_companion):
                    paths.append(path)
        inventory = {'oat_present': folder.exists(), 'companions': {}}
        for path in paths:
            regular(path, missing=True)
            inventory['companions'][path.relative_to(self.project).as_posix()] = stamp(path)
        return paths, inventory

    def invalidate_compiled_carrier(self, relative):
        self.target(relative)
        paths, inventory = self.compiled_carrier_paths(relative)
        before = self.compiled_inventory.setdefault(relative, inventory)
        if before != inventory:
            raise ValueError('Compiled carrier inventory changed while preparing display patch: ' + relative)
        selected = []
        for path in paths:
            rel = path.relative_to(self.project).as_posix()
            self.target(rel)  # Reject malformed/symlinked sidecars before staging deletions.
            if path.exists():
                selected.append(rel)
        for rel in sorted(set(selected) - set(self.deletions)):
            self.deletions.append(rel)
            part = rel.split('/', 1)[0]
            for kind in ('contexts', 'fsconfig'):
                meta = self.metadata_path(part, kind)
                old = self.metadata_pending.get(meta, self.meta.read_lines(meta))
                self.metadata_pending[meta] = self.meta.remove_prefix(old, kind,
                                            ('/' if kind == 'contexts' else '') + rel)

    def validate_inputs(self):
        for relative, before in self.compiled_inventory.items():
            _, inventory = self.compiled_carrier_paths(relative)
            if inventory != before:
                raise ValueError('Compiled carrier inventory changed while preparing display patch: ' + relative)
        for rel, before in self.inputs.items():
            path = regular(self.project / rel, missing=True)
            if stamp(path) != before:
                raise ValueError('Input changed while preparing display patch: ' + rel)
        for path, before in self.external_inputs.items():
            if stamp(regular(path)) != before:
                raise ValueError('External input changed while preparing display patch: ' + str(path))

    def install(self):
        self.validate_inputs()
        _bp = (lambda p: Path(p).as_posix()) if os.name == 'nt' else str
        lines = []
        for row in self.files.values():
            regular(Path(row['candidate']))
            lines.append('\t'.join([_bp(row['candidate']), _bp(self.project / row['target']),
                                    f"{row['mode']:04o}", str(row['uid']), str(row['gid'])]))
        manifest = self.output / 'install.tsv'
        manifest.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
        self.framework('while IFS=$\'\\t\' read -r src dest mode uid gid; do\n'
                       '  chmod "$mode" -- "$src"\n'
                       '  chown "$uid:$gid" -- "$src"\n'
                       'done < "$2"\n'
                       'while IFS=$\'\\t\' read -r src dest mode uid gid; do\n'
                       '  replace_file_if_different "$src" "$dest"\n'
                       # NTFS/DrvFS candidate files may not retain POSIX modes.
                       # Apply the declared mode/owner to the actual ROM file.
                       '  chmod "$mode" -- "$dest"\n'
                       '  chown "$uid:$gid" -- "$dest"\n'
                       'done < "$2"\n', manifest)
        if self.deletions:
            deletion_manifest = self.output / 'compiled-artifacts-removed.txt'
            deletion_manifest.write_text('\n'.join(self.deletions) + '\n', encoding='utf-8', newline='\n')
            self.framework('project_dir="$2"\nwhile IFS= read -r rel; do\n'
                           '  remove_path_if_exists "$project_dir/$rel"\n'
                           'done < "$3"\n', self.project, deletion_manifest)
