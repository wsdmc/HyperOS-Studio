#!/usr/bin/env python3
"""Package only this current-ROM framework run as a Magisk/KernelSU test ZIP."""
from pathlib import Path
import argparse
import json
import re
import stat
import zipfile

HERE = Path(__file__).resolve().parent
CARRIERS = {
    'settings': ('system_ext/priv-app/Settings/Settings.apk', 'system/system_ext/priv-app/Settings/Settings.apk'),
    'services': ('system/system/framework/services.jar', 'system/framework/services.jar'),
    'miui-services': ('system_ext/framework/miui-services.jar', 'system/system_ext/framework/miui-services.jar'),
    'core': ('product/app/SecurityCoreAdd/SecurityCoreAdd.apk', 'system/product/app/SecurityCoreAdd/SecurityCoreAdd.apk'),
}


def package(project, record, output):
    project, record, output = project.resolve(strict=True), record.resolve(strict=True), output.resolve()
    if output.exists(): raise RuntimeError('Use a new test module output name')
    anchors = json.loads((record/'patch/build/anchors.json').read_text())
    if json.loads((record/'idempotence.json').read_text())['status'] != 'passed':
        raise RuntimeError('Framework idempotence validation required')
    if json.loads((record/'semantic-tests.json').read_text())['status'] != 'passed':
        raise RuntimeError('Current-ROM semantic tests required')
    if json.loads((record/'preflight-tests.json').read_text())['status'] != 'passed':
        raise RuntimeError('Action, input and UI preflight validation required')
    properties = {}
    for line in (project/'system/system/build.prop').read_text().splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            if key in {'ro.build.fingerprint', 'ro.build.version.sdk', 'ro.build.version.incremental'}:
                if key in properties and properties[key] != value: raise RuntimeError('Conflicting build identity')
                if not value or any(c in value for c in '|\r\n'): raise RuntimeError('Invalid build identity')
                properties[key] = value
    if set(properties) != {'ro.build.fingerprint', 'ro.build.version.sdk', 'ro.build.version.incremental'}:
        raise RuntimeError('Incomplete current build identity')
    blobs, files, evidence, oats = {}, {}, [], []
    for name, (relative, destination) in CARRIERS.items():
        session = record/name/'session'
        original = session/'original.archive'
        current = project/relative
        if not current.is_file() or current.is_symlink(): raise RuntimeError('Expected regular current carrier')
        # Bounded byte comparison, not an archive/partition snapshot or hash.
        with current.open('rb') as left, original.open('rb') as right:
            while True:
                a, b = left.read(1048576), right.read(1048576)
                if a != b: raise RuntimeError('ROM input changed since framework run: ' + relative)
                if not a: break
        size = original.stat().st_size
        runtime = '/' + relative.removeprefix('system/') if relative.startswith('system/system/') else '/' + relative
        if destination:
            if not (session/'finalized').is_file(): raise RuntimeError('Unfinalized carrier: ' + name)
            candidate = Path((session/'archive.path').read_text().strip())
            files[destination] = candidate
        evidence.append({'name': name, 'input': str(current), 'bytes': size, 'module_path': destination,
                         'runtime_path': runtime})
        if destination and candidate.suffix == '.apk' and (current.parent/'oat').is_dir():
            oats.append(str(Path(destination).parent/'oat'))
    activity = anchors['settings']['activity']
    if not re.fullmatch(r'[A-Za-z0-9_.$]+', activity): raise RuntimeError('Unsafe Activity name')
    blobs['action.sh'] = ('#!/system/bin/sh\n'
        'tri_module=${0%/*}\n'
        'sh "$tri_module/diagnose.sh" > "$tri_module/last-test.txt" 2>&1\n'
        'am start --user current -n com.miui.securitycore/' + activity + '\n').encode()
    blobs['module.prop'] = ('id=op13_tristate_native_test\nname=一加13 三段键原生测试\n'
        'version=2026.11.08-r3\nversionCode=2026110803\nauthor=local\n'
        'description=小米官方界面与选择；动态识别三段键，默认上静音、中震动、下响铃；支持常用动作和自定义脚本。\n').encode()
    for source in sorted((HERE/'test-module').iterdir()):
        if not source.is_file() or source.name == 'contract-checks.sh': continue
        target = 'META-INF/com/google/android/update-binary' if source.name == 'update-binary' else source.name
        blobs[target] = source.read_bytes()
    blobs['META-INF/com/google/android/updater-script'] = b'#MAGISK\n'
    blobs['contracts/oat.txt'] = ('\n'.join(oats)+'\n').encode()
    for oat in oats: blobs[oat+'/.replace'] = b''
    # Android normalizes the comma in the real driver name to an underscore.
    hardware = json.loads((HERE.parents[3]/'devices/oneplus13/config/native_wake_sensors.json').read_text())
    input_name = hardware['SLIDER_INPUT']
    names = {input_name, 'oplus,' + input_name} if ',' not in input_name else {input_name}
    for name in names:
        filename = re.sub(r'[^A-Za-z0-9_-]', '_', name) + '.kl'
        blobs['system/odm/usr/keylayout/'+filename] = ('key %d F3 WAKE\n' % hardware['SLIDER_SCAN']).encode()
    from build_bridge import build as build_bridge
    files['bin/tristate-actions'] = build_bridge(HERE.parents[3], record/'action-bridge')
    report = {'status': 'offline_test_module', 'framework': 'tools/apk_patcher.sh',
              'signing': 'original material retained; no re-signing; ROM verification policy required',
              'properties': properties, 'inputs': evidence, 'oat_overlays': oats,
              'defaults': anchors['defaults'], 'device_operations': False,
              'installation_guards': 'removed at user request; framework build checks retained',
              'hardware_verified': False, 'new_selinux_rules': False,
              'native_integration': 'ROM init service and script assets are installed by native_integration.py; this ZIP tests APK/JAR and actions',
              'keylayout': 'driver-name normalized, scan 61 F3 WAKE'}
    blobs['build-info.json'] = json.dumps(report, ensure_ascii=False, indent=2).encode()
    blobs['README.txt'] = ('管理器安装后按正常流程启用。设置首页→三段键，上/中/下可独立选择预设。\n'
        '需要已有 KSU 元模块或 Magisk 系统挂载能力，以及移植 ROM 原有签名校验兼容策略。\n'
        '模块不自动重启、不改原分区、不删除数据。停用/卸载后取消覆盖，Secure 配置保留。\n'
        '安装时不校验 ROM、DEX、SDK 或硬件；沿用用户要求的测试安装方式。\n'
        'Action 打开详情页并生成 last-test.txt；搜索索引仍是原 AI 键逻辑。\n'
        '测试包：传统三段键编辑本包 t-stage.sh；原生 ROM 使用 /data/system/oplus-tristate/t-stage.sh。\n'
        'cust.sh 提供新版按键动作模板，当前三段键补丁不生成新版按键手势。\n'
        '选择自定义脚本才执行脚本；普通三段事件在系统策略中处理，不轮询。\n'
        '本次功能以设备验证记录为准。\n').encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for target in sorted(set(blobs) | set(files)):
            data = blobs[target] if target in blobs else files[target].read_bytes()
            info = zipfile.ZipInfo(target, (2026,11,6,0,0,0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | (0o755 if target.startswith('bin/') or target.endswith('.sh') or target.endswith('update-binary') else 0o644)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None: raise RuntimeError('Module ZIP validation failed')
        if len(archive.namelist()) != len(set(archive.namelist())): raise RuntimeError('Duplicate module ZIP entries')
    output.with_suffix('.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('project', 'record', 'output'): parser.add_argument('--'+key, type=Path, required=True)
    args = parser.parse_args()
    try: package(args.project, args.record, args.output)
    except (ValueError, RuntimeError, OSError) as error: raise SystemExit('测试模块构建停止：'+str(error))
