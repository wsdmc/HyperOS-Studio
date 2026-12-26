"""Use the framework's Binder-key and full-selector context merge semantics."""
from pathlib import Path
import importlib.util
import os
import sys
import tempfile


def framework(port):
    path = port / 'tools/selinux_merge/selinux_merge.py'
    spec = importlib.util.spec_from_file_location('scheduler_framework_selinux_merge', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def atomic_text(target, text):
    before = target.read_text(encoding='utf-8') if target.is_file() else None
    if text == before:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.scheduler-context-', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as out:
            out.write(text)
        if target.is_file():
            st = target.stat()
            os.chmod(name, st.st_mode & 0o7777)
            os.chown(name, st.st_uid, st.st_gid)
        else:
            os.chmod(name, 0o644)
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


def service_plan(port, project, fragment):
    module = framework(port)
    paths = [project / relative for relative in (
        'system/system/etc/selinux/plat_service_contexts',
        'system_ext/etc/selinux/system_ext_service_contexts',
        'product/etc/selinux/product_service_contexts',
        'vendor/etc/selinux/vendor_service_contexts',
        'odm/etc/selinux/odm_service_contexts',
        'odm/etc/selinux/precompiled_service_contexts')]
    existing = {}
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            key = module.context_key('vendor_service_contexts', line)
            existing.setdefault(key, []).append((module.context_value('vendor_service_contexts', line), path))
    additions, retained = [], []
    for line in fragment.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key = module.context_key('vendor_service_contexts', line)
        value = module.context_value('vendor_service_contexts', line)
        owners = existing.get(key, [])
        if any(assignment != value for assignment, _ in owners):
            raise ValueError('Existing Binder service has a conflicting SELinux label: ' + key)
        if owners:
            retained.append({'service': key, 'owners': [str(path) for _, path in owners]})
        else:
            additions.append(line)
    target = project / 'system_ext/etc/selinux/system_ext_service_contexts'
    before = target.read_text(encoding='utf-8') if target.is_file() else ''
    if additions:
        after, _, conflicts, _ = module.merge_contexts(before, '\n'.join(additions) + '\n', 'vendor_service_contexts')
        if conflicts:
            raise ValueError('Conflicting Binder service assignment')
    else:
        after = before
    return target, after, {'added': additions, 'retained_existing': retained}


def seapp_plan(port, project, fragment):
    module = framework(port)
    target = project / 'system_ext/etc/selinux/system_ext_seapp_contexts'
    before = target.read_text(encoding='utf-8') if target.is_file() else ''
    existing = {}
    for relative in ('system/system/etc/selinux/plat_seapp_contexts',
                     'system_ext/etc/selinux/system_ext_seapp_contexts',
                     'product/etc/selinux/product_seapp_contexts',
                     'vendor/etc/selinux/vendor_seapp_contexts',
                     'odm/etc/selinux/odm_seapp_contexts'):
        path = project / relative
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            key = module.context_key('vendor_seapp_contexts', line)
            existing.setdefault(key, []).append((module.context_value('vendor_seapp_contexts', line), path))
    additions, retained = [], []
    for line in fragment.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key = module.context_key('vendor_seapp_contexts', line)
        value = module.context_value('vendor_seapp_contexts', line)
        owners = existing.get(key, [])
        if any(assignment != value for assignment, _ in owners):
            raise ValueError('Existing QESDSys seapp selector maps to a different domain: ' + key)
        if owners:
            retained.append({'selector': key, 'owners': [str(path) for _, path in owners]})
        else:
            additions.append(line)
    # Filename selects the shared selector grammar; output remains system_ext.
    after, added, conflicts, unavailable = module.merge_contexts(
        before, '\n'.join(additions) + ('\n' if additions else ''), 'vendor_seapp_contexts')
    if conflicts:
        raise ValueError('Existing QESDSys seapp selector maps to a different domain')
    return target, after, {'added': added, 'unavailable': unavailable, 'retained_existing': retained}


def install_seapp(port, project, fragment):
    target, after, report = seapp_plan(port, project, fragment)
    atomic_text(target, after)
    return report
