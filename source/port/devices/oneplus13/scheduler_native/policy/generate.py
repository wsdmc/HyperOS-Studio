#!/usr/bin/env python3
"""Emit this feature's native policy delta for the existing bundle/Maga pipeline."""
import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
LAYOUT = ('system/system/etc/selinux', 'system_ext/etc/selinux',
          'product/etc/selinux', 'vendor/etc/selinux', 'odm/etc/selinux')


def missing_original_types(project):
    policy_text = '\n'.join(p.read_text(encoding='utf-8')
                            for relative in LAYOUT
                            for p in (project / relative).glob('*.cil')
                            if '_debug' not in p.name)
    types = set(re.findall(r'\(type\s+([^\s()]+)\)', policy_text))
    # These are pre-existing source domains, not newly invented replacements.
    required = {'hal_uniperf_default', 'hal_uniperf_default_exec', 'hal_uniperf_service',
                'vendor_hal_perf_default', 'vendor_hal_perf2_service',
                'hal_urcc_default', 'hal_urcc_service', 'vendor_qesdk_app',
                'vendor_qesdk_service', 'vendor_qesdsect', 'vendor_hal_qesdhal_default'}
    return sorted(required - types), sorted(required)


def generate(project):
    missing, required = missing_original_types(project)
    if missing:
        raise ValueError('调度依赖的原包策略尚未合并：' + ', '.join(missing))
    # Own declarations stay in the provider fragment on reruns. The framework
    # removes/rebuilds managed blocks and deduplicates against other providers.
    postboot = (HERE / 'postboot-audit.cil').read_text(encoding='utf-8')
    # The audit fragment uses concrete domains/types from the current merged
    # policy. Never invent substitutes when a different source lacks them.
    referenced = set(re.findall(r'\(allowx?\s+([^\s()]+)\s+([^\s()]+)', postboot))
    required_postboot = {name for pair in referenced for name in pair}
    required_postboot.update(re.findall(r'\(typepermissive\s+([^\s()]+)\)', postboot))
    policy_text = '\n'.join(p.read_text(encoding='utf-8')
                            for relative in LAYOUT
                            for p in (project / relative).glob('*.cil')
                            if 'debug' not in p.name)
    policy_text += '\n' + (HERE / 'scheduler-native.cil').read_text(encoding='utf-8')
    declared = set(re.findall(r'\(type\s+([^\s()]+)\)', policy_text))
    missing_postboot = sorted(required_postboot - declared)
    if missing_postboot:
        raise ValueError('Post-boot audit policy is missing source types: ' + ', '.join(missing_postboot))
    delta = (HERE / 'scheduler-native.cil').read_text(encoding='utf-8') + '\n' + postboot
    return delta, {'required_original_types': sorted(required),
                   'new_domain': 'op13_scheduler_mode',
                   'root_framework_dependency': False,
                   'permissive_added': True,
                   'permissive_domains_added': ['op13_scheduler_mode'],
                   'postboot_audit_required_types': sorted(required_postboot),
                   'postboot_audit_allow_count': 197,
                   'postboot_audit_allowx_count': 5,
                   'property_relabel': False,
                   'compiler': 'existing unified bundle/Maga stage'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    try:
        delta, report = generate(args.project.resolve(strict=True))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(delta, encoding='utf-8', newline='\n')
        if args.report:
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('调度原生策略片段已生成，交由现有 bundle/Maga 合并与编译。')
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
