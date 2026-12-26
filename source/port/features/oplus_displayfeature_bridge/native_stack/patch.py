#!/usr/bin/env python3
"""Build and apply the complete display stack against this invocation's ROM tree."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from stage import Stage, module, regular
from apollo_paths import stage_apollo_paths
from demura_paths import stage_demura_paths
from configuration import features, stc
from generate_policy import generate as policy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'native_fusion'))
_STAGE_CMD_LOCK = threading.Lock()


def run_build(stage, label, command):
    command = list(map(str, command))
    log = stage.output / (label + '.log')
    print('显示修复：' + label, flush=True)
    with log.open('w') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    with _STAGE_CMD_LOCK:
        stage.commands.append({'command': command, 'exit': result.returncode, 'log': str(log)})
    if result.returncode:
        raise ValueError(label + ' failed; see ' + str(log) + '\n' + log.read_text(errors='replace')[-2400:])


def prepare_fusion(stage, args, private, sensor):
    """Close the official private graph against this invocation's final ELF."""
    apex = module('display_fusion_apex', HERE / 'native_fusion/apex_providers.py')
    providers = apex.current_statsd_providers(stage)
    report = private.stage_private_payload(stage, args.fusion_payload,
                                          apex_providers=providers, strict=False)
    libraries = {row['source']: Path(stage.files[row['target']]['candidate'])
                 if row['target'] in stage.files else Path(row['candidate'])
                 for row in report['libraries']}
    current_libcxx = stage.target(stage.system + '/lib64/libc++.so')
    regular(current_libcxx)
    event = module('display_fusion_event', HERE / 'native_fusion/event_preflight.py')
    sensor_api = stage.target(stage.system + '/lib64/libsensor.so')
    regular(sensor_api)
    event_result = event.verify_event_contract(sensor, libraries['libsensorserviceextimpl.so'],
                                              sensor_api, report['entry_symbols'])
    (stage.output / 'event-registration-preflight.json').write_text(json.dumps(event_result, indent=2) + '\n')
    output = args.output / 'native-fusion-bootstrap'
    run_build(stage, 'build-current-fusion-bootstrap', [sys.executable, '-B', HERE / 'native_fusion/build.py',
              '--sensor', sensor, '--extension', libraries['libsensorserviceextimpl.so'],
              '--cwb', libraries['libcwb_client.so'], '--libcxx', current_libcxx,
              '--sensor-api', sensor_api,
              '--ndk', args.ndk, '--output', output, '--entry-symbols', stage.output / 'private-payload.json',
              '--roi-backend', args.fusion_roi_backend,
              '--extension-runtime-path', report['runtime_paths']['extension'],
              '--cwb-runtime-path', report['runtime_paths']['cwb_client']])
    bootstrap = output / 'libop13fusionbootstrap.so'
    private.finalize_private_audit(stage, report, bootstrap_paths=[bootstrap],
                                  apex_providers=providers, strict=True)
    relative = stage.system + '/lib64/libop13fusionbootstrap.so'
    stage.file(relative, bootstrap, 'Current-ROM source-built official Fusion adapter', 0o644, 0, 0)
    stage.runtime_metadata(relative, 'u:object_r:system_lib_file:s0')
    return {'private_payload': report, 'bootstrap': json.loads((output / 'build-result.json').read_text()),
            'event_preflight': event_result,
            'sensor_contract': json.loads((output / 'sensor-contract.json').read_text()),
            'extension_contract': json.loads((output / 'extension-contract.json').read_text()),
            'runtime_verified': False, 'target': relative}


def build(args):
    args.project = args.project.resolve(strict=True)
    args.port = args.port.resolve(strict=True)
    regular(args.profile)
    if any(p.is_symlink() for p in (args.output, *args.output.parents)):
        raise ValueError('Output path cannot contain symlinks')
    args.output = args.output.resolve()
    if args.output.is_relative_to(args.project) or args.project.is_relative_to(args.output):
        raise ValueError('Output must be outside the project')
    if args.output.exists() and any(args.output.iterdir()):
        raise ValueError('Output directory must be empty')
    args.output.mkdir(parents=True, exist_ok=True)
    stage = Stage(args.project, args.port, args.output)
    feature = args.feature_xml.absolute()
    regular(feature)
    feature_rel = feature.relative_to(args.project).as_posix()
    if not feature_rel.startswith('product/etc/device_features/') or feature.suffix != '.xml':
        raise ValueError('PORT_SOURCE_DEVICE_FEATURE_FILE must select a current product device XML')
    feature_dir = HERE.parent
    result = {'schema': 1, 'status': 'preparing', 'project': str(args.project),
              'input_device_features': feature_rel, 'installed': False,
              'rom_components_patched_from_current_input': True,
              'device_operations': False, 'image_packed': False}
    try:
        stage.observe_external(args.profile)
        result['apollo_paths'] = stage_apollo_paths(stage, args.profile, args.coloros)
        result['demura_paths'] = stage_demura_paths(stage, args.profile, args.coloros)
        if args.color_props is not None and args.color_props.exists():
            stage.observe_external(args.color_props)
        inputs = module('display_runtime_inputs', HERE / 'runtime/generate_inputs.py')
        stage.observe_external(args.coloros / 'my_product/etc/fusionlight_profile/fusionlight_Main_1_3.json')
        for _, filename, _ in inputs.LUT_INPUTS:
            stage.observe_external(args.coloros / 'odm/etc/PanelChaplin' / filename)
        # Preflight all metadata and current targets before expensive generation.
        for part in ('system', 'system_ext', 'product', 'vendor', 'odm'):
            for kind in ('contexts', 'fsconfig'):
                stage.metadata_path(part, kind)
        stage.migrate_aidl(feature_dir)
        stage.contexts(feature_dir)
        stage.text(feature_rel, features, 'Current XML: ordinary/expert UI and calibrated parameter ranges')
        stage.text('vendor/etc/snapdragon_color_libs_config.xml', stc, 'Append STC plugin after the four factory libraries')
        stage.properties(args.color_props)
        for part in (stage.system, 'system_ext', 'product', 'vendor', 'odm'):
            for path in (args.project / part / 'etc/selinux').glob('*.cil'):
                stage.target(path.relative_to(args.project).as_posix())
        guard = json.loads((HERE / 'runtime/vendor_abi_contract.json').read_text())
        for row in guard['guards']:
            stage.target(row['path'])
            stage.observe_external(args.coloros / row['path'])
        stage.target(guard['qsh_path'])
        stage.observe_external(args.coloros / guard['qsh_path'])
        capability = json.loads((HERE / 'runtime/capability_contract.json').read_text())
        for name in capability['stc_libraries']:
            for part in ('vendor', 'odm'):
                stage.target(part + '/lib64/' + name)
        stage.target(stage.system + '/framework/framework.jar')
        delta, policy_report = policy(args.project, preparing=True, fusion=args.cwb_backend == 'coloros-native')
        (args.output / 'runtime-policy.cil').write_text(delta)
        result['policy'] = policy_report
        # The same files are observed before generation and checked again before commit.
        for rel in (stage.system + '/framework/services.jar', 'system_ext/framework/miui-services.jar',
                    'system_ext/priv-app/Settings/Settings.apk',
                    'system_ext/priv-app/MiuiSystemUI/MiuiSystemUI.apk', stage.system + '/lib64/libsensorservice.so',
                    'system_ext/lib64/libsurfaceflinger.so', 'system_ext/lib64/libmisurfaceflinger.so',
                    'vendor/lib64/hw/mapper.qti.so', 'odm/lib64/hw/displayfeature.default.so'):
            stage.target(rel)
        for part in ('vendor', 'odm', stage.system):
            for p in (args.project / part / 'lib64').glob('*.so'):
                if p.name in ('libbinder.so', 'libbinder_ndk.so', 'libutils.so', 'libsdm-disp-vndapis.so',
                              'libc++.so', 'sensors.qsh.so', 'sensors.qsh_wrapper.so', 'libcwb_qcom_aidl.so'):
                    stage.target(p.relative_to(args.project).as_posix())
        resources = module('display_color_resources', HERE / 'resources.py')
        resource_inputs = resources.input_paths(args.project)
        for relative in resource_inputs:
            stage.target(relative)
        backend = args.cwb_backend
        res_cmd = [sys.executable, '-B', HERE / 'resources.py',
                   '--project', args.project, '--port', args.port, '--output', args.output / 'resources']
        runtime_cmd = [sys.executable, '-B', HERE / 'runtime/build.py', '--project', args.project,
                       '--output', args.output / 'runtime', '--ndk', args.ndk,
                       '--coloros', args.coloros, '--profile', args.profile, '--cwb-backend', backend]
        if args.test:
            runtime_cmd += ['--test']
        java_cmd = [sys.executable, '-B', HERE / 'java/build.py',
                    '--project', args.project, '--port', args.port, '--output', args.output / 'java',
                    '--cwb-backend', backend]
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            res_fut = pool.submit(run_build, stage, 'patch-current-color-resources', res_cmd)
            rt_fut = pool.submit(run_build, stage, 'build-runtime', runtime_cmd)
            java_fut = pool.submit(run_build, stage, 'patch-current-java', java_cmd)
            res_fut.result()
            resource_result = json.loads((args.output / 'resources/result.json').read_text())
            if resource_result['input_inventory'] != resource_inputs:
                raise ValueError('Color resource carrier inventory changed during preparation')
            stage.warnings.extend(resource_result['warnings'])
            result['resources'] = resource_result
            for row in resource_result['carriers']:
                if 'candidate' in row:
                    stage.file(row['target'], Path(row['candidate']),
                               'Append required color modes to current Android resource definitions')
            elf = module('display_elf_stage', HERE / 'elf/patch.py')
            host_tag = 'windows-x86_64' if os.name == 'nt' else 'linux-x86_64'
            elf_result = elf.generate(args.project, args.output / 'elf', args.ndk / 'toolchains/llvm/prebuilt' / host_tag / 'bin', backend)
            for rel, candidate in elf_result['targets'].items():
                stage.file(rel, Path(candidate), 'Current ELF symbol and instruction patch')
            fusion = None
            if backend == 'coloros-native':
                if args.fusion_payload is None:
                    raise ValueError('Native Fusion requires the audited package payload directory')
                private = module('display_fusion_private', HERE / 'native_fusion/private_payload.py')
                loader = module('display_fusion_loader', HERE / 'native_fusion/sensor_loader.py')
                config = module('display_fusion_config', HERE / 'native_fusion/config_payload.py')
                hardware = module('display_fusion_hardware', HERE / 'native_fusion/hardware_inputs.py')
                sensor_rel = stage.system + '/lib64/libsensorservice.so'
                if sensor_rel not in elf_result['targets']:
                    raise ValueError('Native Fusion requires current SensorService migration')
                sensor = loader.stage_sensor_loader(stage, Path(elf_result['targets'][sensor_rel]), sensor_rel)
                hardware_result = hardware.stage_hardware_inputs(
                    stage, args.fusion_payload, migration_report=elf_result['reports'][sensor_rel])
                (stage.output / 'hardware-inputs-current.json').write_text(json.dumps(hardware_result, indent=2) + '\n')
                # Dynamic metadata is finalized before deriving runtime addresses.
                fusion = prepare_fusion(stage, args, private, Path(sensor['candidate']))
                fusion['loader'] = sensor
                fusion['hardware_inputs'] = hardware_result
                fusion['configuration'] = config.stage_configuration(
                    stage, args.fusion_payload, args.panel_id, model_aliases=args.model_alias,
                    brightness_values=HERE / 'native_fusion/brightness_values.xml')
            rt_fut.result()
            runtime = json.loads((args.output / 'runtime/manifest.json').read_text())
            for rel, candidate in runtime['files'].items():
                stage.file(rel, args.output / 'runtime' / candidate, 'Build self-developed runtime from source', 0o644, 0, 0)
                context = ('u:object_r:system_lib_file:s0' if rel.startswith('system/')
                           else 'u:object_r:vendor_file:s0')
                if rel == 'odm/lib64/hw/displayfeature.default.so':
                    context = 'u:object_r:vendor_file:s0'
                stage.runtime_metadata(rel, context)
            java_fut.result()
            java = json.loads((args.output / 'java/result.json').read_text())
            for row in java['carriers']:
                if 'candidate' in row:
                    stage.file(row['target'], Path(row['candidate']), 'Current DEX semantic seams and source-built helpers')
                    if row.get('changed_entries'):
                        stage.invalidate_compiled_carrier(row['target'])
        if backend == 'coloros-native':
            migration = module('display_fusion_migration', HERE / 'native_fusion/cwb_migration.py')
            fusion['retired_library'] = migration.retire_helper_library(
                stage, elf_result['reports'][sensor_rel], java['cwb_migration'])
        if elf_result['skipped'] or not java['complete'] or not resource_result['complete']:
            raise ValueError('Dependent display runtime group incomplete; no project writes: ' +
                             json.dumps(elf_result['skipped'], ensure_ascii=False))
        marker = stage.system + '/etc/oplus-display-stack.json'
        stage.file(marker, json.dumps({'schema': 1, 'revision': 'v0.6-native',
                   'capability_profile': runtime['capability_profile'],
                   'input_device_features': feature_rel, 'cct_implemented': False,
                   'cwb_backend': backend, 'fusion_roi_backend': args.fusion_roi_backend,
                   'temperature_thermal_policy_added': False, 'ltpo_changed': False}, indent=2) + '\n',
                   'Identify complete native display runtime for policy provider', 0o644, 0, 0)
        stage.runtime_metadata(marker, 'u:object_r:system_file:s0')
        stage.finish_metadata()
        if resources.input_paths(args.project) != resource_inputs:
            raise ValueError('Color resource carrier inventory changed before installation')
        stage.validate_inputs()
        result.update(status='prepared', files=list(stage.files.values()), warnings=stage.warnings,
                      removed_compiled_artifacts=stage.deletions,
                      commands=stage.commands, elf=elf_result, java=java, native_fusion=fusion,
                      runtime_manifest=str(args.output / 'runtime/manifest.json'))
        if args.apply:
            result.update(status='applying', commit_started=True)
            (args.output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
            stage.install()
            result.update(status='installed_pending_policy', installed=True,
                          final_policy='Run existing upstream-policy and policy phases before packing')
        (args.output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        return result
    except Exception as error:
        result.update(status='commit_failed' if result.get('commit_started') else 'failed',
                      error=str(error), commands=stage.commands, warnings=stage.warnings)
        (args.output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('project', 'port', 'output', 'profile', 'feature-xml', 'ndk', 'coloros'):
        parser.add_argument('--' + flag, required=True, type=Path)
    parser.add_argument('--color-props', type=Path)
    parser.add_argument('--cwb-backend', choices=('custom', 'coloros-native'), default='custom')
    parser.add_argument('--fusion-payload', type=Path)
    parser.add_argument('--fusion-roi-backend', choices=('hardware-cwb', 'native-sampling'), default='hardware-cwb')
    parser.add_argument('--panel-id', action='append', type=int, default=[])
    parser.add_argument('--model-alias', action='append', default=[])
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--test', action='store_true')
    args = parser.parse_args()
    try:
        report = build(args)
        print('显示原生插件：' + report['status'] + '；记录 ' + str(args.output / 'result.json'))
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('显示原生插件失败：' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
