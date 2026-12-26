"""Display runtime delta consumed by the existing bundle/Maga policy workflow."""
import argparse
import json
from pathlib import Path
import re
import sys

from native_fusion.bootstrap_policy_requirements import verify as verify_fusion_policy

ENDPOINTS = {
    'vendor.oplus.hardware.cwb.ICwbService/default': 'hal_cwb_service',
    'vendor.oplus.hardware.oplusSensor.ISensorFeature/default': 'hal_oplus_sensor_aidl_service',
    'vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature/default': 'oplus_hal_displaypanel_service',
}
RULES = [
    ('system_server', 'self', 'unix_stream_socket', 'create connect read write getattr getopt setopt shutdown'),
    ('system_server', 'vendor_hal_display_color_default', 'unix_stream_socket', 'connectto'),
    ('vendor_hal_display_color_default', 'self', 'unix_stream_socket', 'create bind listen accept connect read write getattr getopt setopt shutdown'),
    ('hal_graphics_composer_default', 'self', 'unix_stream_socket', 'create bind listen accept read write getattr getopt setopt shutdown'),
    ('vendor_hal_display_color_default', 'hal_graphics_composer_default', 'unix_stream_socket', 'connectto'),
    ('hal_graphics_composer_default', 'oplus_hal_displaypanel_service', 'service_manager', 'find'),
    ('vendor_hal_display_color_default', 'oplus_hal_displaypanel_service', 'service_manager', 'find'),
    ('hal_graphics_composer_default', 'oplus_hal_displaypanelfeature', 'binder', 'call transfer'),
    ('vendor_hal_display_color_default', 'oplus_hal_displaypanelfeature', 'binder', 'call transfer'),
    ('oplus_hal_displaypanelfeature', 'hal_graphics_composer_default', 'binder', 'transfer'),
    ('oplus_hal_displaypanelfeature', 'vendor_hal_display_color_default', 'binder', 'transfer'),
    ('system_server', 'hal_cwb_service', 'service_manager', 'find'),
    ('system_server', 'hal_oplus_sensor_aidl_service', 'service_manager', 'find'),
    ('system_server', 'hal_graphics_composer_default', 'binder', 'call transfer'),
    ('hal_graphics_composer_default', 'system_server', 'binder', 'call transfer'),
    ('system_server', 'hal_oplus_sensor_aidl_default', 'binder', 'call transfer'),
    ('hal_oplus_sensor_aidl_default', 'system_server', 'binder', 'transfer'),
    ('system_server', 'oplus_hal_displaypanel_service', 'service_manager', 'find'),
    ('system_server', 'oplus_hal_displaypanelfeature', 'binder', 'call transfer'),
    ('oplus_hal_displaypanelfeature', 'system_server', 'binder', 'transfer'),
]

# Diagnostic permission changes are explicitly confined to this concrete domain.
# Never substitute an attribute such as domain/appdomain as the rule source.
PERMISSIVE_DOMAINS = ('misight',)
MISIGHT_RULES = [
    ('misight', 'self', 'capability', 'sys_admin sys_ptrace sys_resource dac_read_search net_admin net_raw'),
    ('misight', 'self', 'capability2', 'syslog audit_read'),
    ('misight', 'domain', 'binder', 'call transfer'),
    ('misight', 'domain', 'fd', 'use'),
    ('misight', 'service_manager_type', 'service_manager', 'find'),
    ('misight', 'hwservice_manager_type', 'hwservice_manager', 'find'),
    *[('misight', target, kind, permissions)
      for target in ('file_type', 'proc_type', 'sysfs_type')
      for kind, permissions in (
          ('file', 'read getattr open'),
          ('dir', 'read getattr open search'),
          ('lnk_file', 'read getattr open'))],
    ('misight', 'domain', 'process', 'getattr'),
    ('misight', 'domain', 'dir', 'read getattr open search'),
    ('misight', 'domain', 'file', 'read getattr open'),
    ('misight', 'domain', 'lnk_file', 'read getattr open'),
    ('misight', 'self', 'unix_stream_socket', 'create bind listen accept connect read write getattr getopt setopt shutdown'),
    ('misight', 'self', 'unix_dgram_socket', 'create bind connect read write getattr getopt setopt shutdown recvfrom sendto'),
    ('misight', 'self', 'netlink_generic_socket', 'create bind read write getattr getopt setopt'),
    ('misight', 'self', 'netlink_route_socket', 'create bind read write getattr getopt setopt nlmsg_read'),
    ('misight', 'self', 'netlink_kobject_uevent_socket', 'create bind read getattr getopt setopt'),
    ('misight', 'self', 'sock_file', 'create read write getattr setattr open unlink'),
]


def policy_inventory(project, system):
    """Validate declarations from current policy, including classcommon perms."""
    symbols, concrete_types, classes, commons, inherits = set(), set(), {}, {}, {}
    paths = []
    for part in (system, 'system_ext', 'product', 'vendor', 'odm'):
        for path in sorted((project / part / 'etc/selinux').glob('*.cil')):
            paths.append(str(path))
            source = re.sub(r';[^\n]*', '', path.read_text())
            declarations = re.findall(r'\((type|typeattribute)\s+([^\s()]+)\s*\)', source)
            symbols.update(name for _, name in declarations)
            concrete_types.update(name for kind, name in declarations if kind == 'type')
            for kind, name, permissions in re.findall(
                    r'\((class|common)\s+([^\s()]+)\s+\(([^()]*)\)\s*\)', source):
                collection = classes if kind == 'class' else commons
                collection.setdefault(name, set()).update(permissions.split())
            for kind, common in re.findall(r'\(classcommon\s+([^\s()]+)\s+([^\s()]+)\s*\)', source):
                if kind in inherits and inherits[kind] != common:
                    raise ValueError('Conflicting current policy classcommon: ' + kind)
                inherits[kind] = common
    for kind, common in inherits.items():
        if kind not in classes or common not in commons:
            raise ValueError('Missing current policy class/common: ' + kind + '/' + common)
        classes[kind].update(commons[common])
    return symbols, concrete_types, classes, paths


def validate_policy_rules(rules, symbols, concrete_types, classes):
    if PERMISSIVE_DOMAINS != ('misight',) or any(rule[0] != 'misight' for rule in MISIGHT_RULES):
        raise ValueError('Diagnostic policy source/permissive whitelist changed')
    if 'misight' not in concrete_types:
        raise ValueError('Diagnostic policy requires concrete current type: misight')
    required = {v for a, b, _, _ in rules for v in (a, b) if v != 'self'}
    missing = required - symbols
    if missing:
        raise ValueError('Display policy missing current types: ' + ', '.join(sorted(missing)))
    for _, _, kind, permissions in rules:
        if kind not in classes:
            raise ValueError('Display policy missing current class: ' + kind)
        missing_permissions = set(permissions.split()) - classes[kind]
        if missing_permissions:
            raise ValueError('Display policy missing current permissions for ' + kind + ': ' +
                             ', '.join(sorted(missing_permissions)))


def generate(project, preparing=False, fusion=False):
    project = Path(project)
    system = 'system/system' if (project / 'system/system').is_dir() else 'system'
    if not preparing and not (project / system / 'etc/oplus-display-stack.json').exists():
        return '; Complete display stack is not installed; no runtime delta.\n', {'active': False}
    if not preparing:
        marker = json.loads((project / system / 'etc/oplus-display-stack.json').read_text())
        fusion = marker.get('cwb_backend') == 'coloros-native'
    symbols, concrete_types, classes, policy_paths = policy_inventory(project, system)
    validate_policy_rules(RULES + MISIGHT_RULES, symbols, concrete_types, classes)
    contexts = project / 'vendor/etc/selinux/vendor_service_contexts'
    rows = {}
    for line in contexts.read_text().splitlines():
        fields = line.split()
        if fields and fields[0] in ENDPOINTS:
            if len(fields) != 2 or fields[0] in rows:
                raise ValueError('Duplicate or malformed display service label')
            rows[fields[0]] = fields[1]
    for service, label in ENDPOINTS.items():
        if rows.get(service) != f'u:object_r:{label}:s0':
            raise ValueError('Unreviewed current service label: ' + service)
    fusion_report = verify_fusion_policy(project) if fusion else None
    fusion_rules = fusion_report['narrow_missing_rules'] if fusion_report else []
    selected_rules = RULES + fusion_rules + MISIGHT_RULES
    validate_policy_rules(selected_rules, symbols, concrete_types, classes)
    rules = [f'(allow {a} {b} ({kind} ({permissions})))' for a, b, kind, permissions in selected_rules]
    permissive = [f'(typepermissive {domain})' for domain in PERMISSIVE_DOMAINS]
    return ('; Display stack v0.6 sockets, PanelFeature and CWB AIDL\n' +
            '\n'.join(rules[:len(RULES) + len(fusion_rules)]) + '\n' +
            '; Authorized diagnostic delta: source and permissive domain only misight\n' +
            '\n'.join(rules[len(RULES) + len(fusion_rules):] + permissive) + '\n'), {
        'active': True, 'rules': len(rules), 'service_labels_checked': ENDPOINTS,
        'fusion_memory_policy': fusion_report,
        'display_rules': len(RULES), 'fusion_missing_rules': len(fusion_rules),
        'misight_diagnostic_rules': len(MISIGHT_RULES),
        'diagnostic_source_domains': ['misight'],
        'permissive_added': True, 'permissive_domains': list(PERMISSIVE_DOMAINS),
        'current_types_classes_permissions_checked': True, 'policy_inputs': policy_paths,
        'compiled': False, 'compiler': 'existing bundle/Maga final stage'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    try:
        text, report = generate(args.project)
        args.output.write_text(text)
        if args.report:
            args.report.write_text(json.dumps(report, indent=2) + '\n')
    except (OSError, ValueError) as error:
        print('Display policy: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
