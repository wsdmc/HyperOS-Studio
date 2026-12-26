"""Bind a pipeline to its selected, unpacked ROM inputs before patching."""
from pathlib import Path
import json
import os
import shutil


def _strip_win_verbatim(value):
    raw = str(os.fspath(value))
    if os.name == 'nt':
        if raw.startswith('\\\\?\\UNC\\') or raw.startswith('//?/UNC/'):
            return '\\\\' + raw[8:]
        if raw.startswith('\\\\?\\') or raw.startswith('//?/'):
            return raw[4:]
    return raw


def directory(value):
    path = Path(os.path.abspath(_strip_win_verbatim(value)))
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError('ROM input must not traverse a symlink: ' + str(path))
    if not path.is_dir():
        raise ValueError('Unpacked ROM directory missing: ' + str(path))
    return Path(_strip_win_verbatim(path.resolve()))


def record_directory(value, project, *sources):
    path = Path(os.path.abspath(_strip_win_verbatim(value)))
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError('Record path must not traverse a symlink: ' + str(path))
    for root in (Path(_strip_win_verbatim(Path(project).resolve())), *(Path(_strip_win_verbatim(Path(s).resolve())) for s in sources)):
        if path == root or path.is_relative_to(root) or root.is_relative_to(path):
            raise ValueError('Record directory overlaps project or input: ' + str(path))
    if path.exists() and not path.is_dir():
        raise ValueError('Record path is not a directory: ' + str(path))
    return path


def read_selection(project, base=None, donor=None):
    if bool(base) != bool(donor):
        raise ValueError('--base and --donor must be supplied together')
    manifest = Path(project) / '.port-sources.json'
    saved = json.loads(manifest.read_text()) if manifest.is_file() else None
    if saved is not None and saved.get('schema') != 1:
        raise ValueError('Unsupported ROM input manifest')
    if base is None and saved is None:
        return None
    base = directory(base if base is not None else saved['base'])
    donor = directory(donor if donor is not None else saved['donor'])
    target = Path(project).resolve()
    for source in (base, donor):
        if source == target or source.is_relative_to(target) or target.is_relative_to(source):
            raise ValueError('ROM input overlaps the output project: ' + str(source))
    if base == donor:
        raise ValueError('ColorOS and Xiaomi inputs must be different directories')
    if saved:
        saved_base = directory(saved['base'])
        saved_donor = directory(saved['donor'])
        if base != saved_base or donor != saved_donor:
            raise ValueError('Selected ROM inputs differ from the assembled project; use a fresh project')
    return {'schema': 1, 'base': str(base), 'donor': str(donor)}


def configure_environment(env, project, record, base=None, donor=None):
    selection = read_selection(project, base, donor)
    sources = (selection['base'], selection['donor']) if selection is not None else ()
    record = record_directory(record, project, *sources)
    if selection is None:
        return None
    base = Path(selection['base'])
    donor = Path(selection['donor'])
    candidates = [base / 'odm/build.prop', base / 'odm/etc/build.prop']
    identity = next((path for path in candidates if path.is_file()), None)
    if identity is None or identity.is_symlink():
        raise ValueError('Current ColorOS ODM identity property file missing or unsafe')
    record.mkdir(parents=True, exist_ok=True)
    snapshot = record / 'selected-base-identity.prop'
    for output in (snapshot, record / 'selected-inputs.json'):
        if output.is_symlink() or (output.exists() and (not output.is_file() or output.stat().st_nlink != 1)):
            raise ValueError('Unsafe record output: ' + str(output))
    contents = identity.read_bytes()
    if snapshot.exists() and snapshot.read_bytes() != contents:
        raise ValueError('Base identity changed within this pipeline record')
    snapshot.write_bytes(contents)
    env.update(OP13_COLOROS_ROOT=str(base), OP13_XIAOMI_ROOT=str(donor),
               OP13_CAMERA_DONOR_ROOT=str(base), OP13_CAMERA_OS4_ROOT=str(donor),
               DISPLAYFEATURE_COLOROS_ROOT=str(base), SELINUX_CONTEXT_BASE_ROOT=str(base),
               PORT_BASE_IDENTITY_FILE=str(snapshot))
    selection['identity_source'] = str(identity)
    selection['identity_snapshot'] = str(snapshot)
    (record / 'selected-inputs.json').write_text(json.dumps(selection, indent=2) + '\n')
    return selection


def prepare_xiaomi_runtime(donor, destination):
    """Stage only the compiler and Bionic loader from this Xiaomi input."""
    source = directory(donor) / 'system/system'
    relative = ('bin/secilc', 'bin/bootstrap/linker64',
                'lib64/bootstrap/libc.so', 'lib64/bootstrap/libdl.so',
                'lib64/bootstrap/libm.so')
    for item in relative:
        path = source / item
        if path.is_symlink() or not path.is_file():
            raise ValueError('Current Xiaomi policy runtime input missing or unsafe: ' + str(path))
    rows = []
    for item in relative:
        target = Path(destination) / 'system' / item
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / item, target)
        target.chmod(0o755 if item.startswith('bin/') else 0o644)
        rows.append({'source': str(source / item), 'runtime': 'system/' + item})
    return rows
