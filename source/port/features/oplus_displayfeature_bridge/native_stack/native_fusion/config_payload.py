"""Stage calibrated brightness resources against the current port input.

The caller owns the Stage transaction, device identity, native ABI validation,
and the single CWB owner. This module never installs a candidate or touches a
device. ROM-owned APKs are rebuilt from current bytes through apk_patcher.
"""
from __future__ import annotations

import copy
import difflib
import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path, PurePosixPath
import xml.etree.ElementTree as ET
import zipfile


ANDROID = '{http://schemas.android.com/apk/res/android}'
BRIGHTNESS_KEYS = {
    'ro.display.brightness.curve.name', 'ro.display.brightness.brightness.mode',
    'ro.display.brightness.new.animation', 'ro.display.brightness.dobly.enter.rate',
    'ro.display.brightness.dobly.exit.rate', 'persist.sys.op13.ghbm.enter_lux',
    'persist.sys.op13.ghbm.exit_lux', 'persist.sys.op13.coloros_native_fusion',
    'persist.sys.op13.linear_slider', 'ro.vendor.oplus.sensor.high_pwm_rgb',
    'ro.vendor.hbm_backlight.enable', 'ro.vendor.localhbm.enable',
    'vendor.manualbrightness_ltm_disable',
}
BRIGHTNESS_RESOURCES = {
    'config_ambientBrighteningThresholds', 'config_ambientDarkeningThresholds',
    'config_ambientThresholdLevels', 'config_autoBrightnessDisplayValuesNits',
    'config_autoBrightnessLcdBacklightValues', 'config_autoBrightnessLevels',
    'config_screenBrighteningThresholds', 'config_screenDarkeningThresholds',
    'config_screenThresholdLevels', 'config_refactor_brightness_policy',
    'config_brightnessRampRateFast', 'config_screenBrightnessDimFloat',
    'config_screenBrightnessSettingDefaultFloat',
    'config_screenBrightnessSettingMaximumFloat',
    'config_screenBrightnessSettingMinimumFloat',
    'config_autoBrightnessAdjustmentMaxGamma',
    'config_autoBrightnessBrighteningLightDebounce',
    'config_autoBrightnessDarkeningLightDebounce', 'config_brightness_ramp_rate_fast',
    'config_brightness_ramp_rate_slow', 'config_screenBrightnessDim_hyper',
    'config_screenBrightnessSettingDefault_hyper',
    'config_screenBrightnessSettingMaximum_hyper',
    'config_screenBrightnessSettingMinimum_hyper',
}
FUSION_LIGHT_NAME = 'OPLUS Fusion Light Sensor Next Gen'
FUSION_LIGHT_TYPE = 'android.sensor.light'


def regular(path):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
        raise ValueError('Expected regular configuration input: ' + str(path))
    return path


def source(stage, payload, relative):
    p = PurePosixPath(relative)
    if p.is_absolute() or '..' in p.parts or '\\' in relative:
        raise ValueError('Unsafe payload member: ' + relative)
    return stage.observe_external(regular(payload / relative))


def current(stage, relative):
    """Read prior candidates when sharing a display transaction."""
    path = stage.target(relative)
    return Path(stage.files[relative]['candidate']) if relative in stage.files else path


def semantic(node):
    return (node.tag, tuple(sorted(node.attrib.items())), (node.text or '').strip(),
            tuple(semantic(child) for child in node))


def stage_file(stage, relative, data, reason, report, origin=None):
    target = current(stage, relative)
    raw = data.read_bytes() if isinstance(data, Path) else data
    if isinstance(raw, str):
        raw = raw.encode('utf-8')
    changed = not target.exists() or target.read_bytes() != raw
    report['files'].append({'target': relative, 'source': origin, 'changed': changed, 'reason': reason})
    if not changed:
        return
    stage.file(relative, raw, reason)
    if (stage.project / relative).is_file():
        # Content-only patches retain the current owner, mode and SELinux label.
        return
    # Partition-specific data labels are explicit, including all new directories.
    part, inner = relative.split('/', 1)
    label = 'u:object_r:vendor_configs_file:s0' if part in ('vendor', 'odm') else 'u:object_r:system_file:s0'
    stage.runtime_metadata(relative, label)
    parent = PurePosixPath(inner).parent
    while str(parent) != '.':
        path = part + '/' + parent.as_posix()
        if not (stage.project / path).exists():
            directory_label = 'u:object_r:vendor_file:s0' if part in ('vendor', 'odm') else 'u:object_r:system_file:s0'
            stage.merge_metadata(part, 'contexts', ['/' + re.escape(path) + ' ' + directory_label])
        parent = parent.parent


def validate_ddc(path):
    root = ET.parse(regular(path)).getroot()
    if root.tag != 'displayConfiguration':
        raise ValueError('Unknown DisplayDeviceConfig document')
    points = [(float(n.findtext('value')), float(n.findtext('nits')))
              for n in root.findall('screenBrightnessMap/point')]
    if len(points) < 256 or any(not math.isfinite(v) or not math.isfinite(n) for v, n in points):
        raise ValueError('Incomplete/non-finite calibrated brightness map')
    if points[0][0] != 0 or points[-1][0] != 1 or points[0][1] < 0:
        raise ValueError('Brightness map must cover the normalized domain')
    if any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(points, points[1:])):
        raise ValueError('Brightness map must be monotone')
    mappings = root.findall('autoBrightness/luxToBrightnessMapping')
    defaults = [n for n in mappings if n.findtext('mode', 'default') == 'default'
                and n.findtext('setting', 'normal') == 'normal']
    if len(defaults) != 1:
        raise ValueError('Expected one default/normal calibrated auto map')
    auto = [(float(n.findtext('first')), float(n.findtext('second')))
            for n in defaults[0].findall('map/point')]
    if not auto or auto[0][0] != 0 or any(not math.isfinite(x) or not 0 <= y <= 1 for x, y in auto):
        raise ValueError('Invalid default/normal auto map')
    if any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(auto, auto[1:])):
        raise ValueError('Auto map must be monotone')
    hbm = root.find('highBrightnessMode')
    if hbm is None or hbm.get('enabled') != 'true':
        raise ValueError('Calibrated DDC has no enabled HBM data')
    transition = float(hbm.findtext('transitionPoint'))
    if not 0 < transition < 1:
        raise ValueError('Invalid HBM transition')
    return {'map_points': len(points), 'nit_max': points[-1][1], 'auto_points': len(auto),
            'hbm_transition': transition, 'hbm_min_lux': float(hbm.findtext('minimumLux'))}


def stage_ddc(stage, payload, panel_ids, report):
    ids = tuple(sorted(set(int(value) for value in panel_ids)))
    if not ids or any(value <= 0 or value >= (1 << 63) for value in ids):
        raise ValueError('The device entry must supply validated physical display IDs')
    candidates = []
    for path in sorted((payload / 'system/product/etc/displayconfig').glob('display*.xml')):
        regular(path)
        root = ET.parse(path).getroot()
        if len(root.findall('screenBrightnessMap/point')) >= 256:
            stage.observe_external(path)
            validate_ddc(path)
            candidates.append(path)
    if not candidates or len({ET.tostring(ET.parse(path).getroot()) for path in candidates}) != 1:
        raise ValueError('Complete calibrated DDC candidates missing or disagree')
    canonical = candidates[0]
    raw = canonical.read_bytes()
    canonical_root = ET.fromstring(raw)
    if canonical_root.findall('lightSensor'):
        raise ValueError('Package calibrated DDC already selects an unexpected ambient light sensor')
    closing = b'</displayConfiguration>'
    if raw.count(closing) != 1:
        raise ValueError('Calibrated DDC closing tag is ambiguous')
    # Current SensorData.loadAmbientLightSensorConfig consumes this explicit
    # name/type ahead of its fallback getDefaultSensor(TYPE_LIGHT) selection.
    selected = raw.replace(closing, ('  <lightSensor>\n'
        '    <type>' + FUSION_LIGHT_TYPE + '</type>\n'
        '    <name>' + FUSION_LIGHT_NAME + '</name>\n'
        '  </lightSensor>\n</displayConfiguration>').encode('utf-8'))
    selected_root = ET.fromstring(selected)
    stripped = copy.deepcopy(selected_root)
    stripped.remove(stripped.find('lightSensor'))
    if semantic(stripped) != semantic(canonical_root):
        raise ValueError('Ambient source selection changed unrelated calibration data')
    names = {f'display_id_{value}.xml' for value in ids}
    names.update(f'display_{value & ~(1 << 62)}.xml' for value in ids)
    names.update(f'display_port_{value & 255}.xml' for value in ids)
    # No .replace translation: unrelated layouts/configurations remain intact.
    report['ddc'] = {'physical_ids': ids, 'aliases': sorted(names),
                     'source': canonical.relative_to(payload).as_posix(),
                     'contract': validate_ddc(canonical), 'delete_directory': False,
                     'ambient_light_sensor': {'name': FUSION_LIGHT_NAME, 'type': FUSION_LIGHT_TYPE,
                                              'expected_handle': 1001, 'fallback_default_avoided': True}}
    for partition in ('product', 'vendor'):
        for name in sorted(names):
            stage_file(stage, partition + '/etc/displayconfig/' + name, selected,
                       'One calibrated map for every real panel and its stable/port aliases', report,
                       canonical.relative_to(payload).as_posix())


def aliases(values):
    result = tuple(sorted(set(str(value) for value in values if value)))
    if any(not re.fullmatch(r'[A-Za-z0-9_.-]+', value) or value in ('.', '..') for value in result):
        raise ValueError('Unsafe device model alias')
    return result


def preserve_composition(text, desired):
    root = ET.fromstring(text)
    nodes = list(root.iter('predictComposition'))
    matches = list(re.finditer(r'(<predictComposition\s*>)([^<]*)(</predictComposition\s*>)', text))
    if len(nodes) != 1 or len(matches) != 1 or desired not in ('0', '1'):
        raise ValueError('Unknown composition flag structure')
    match = matches[0]
    return text[:match.start(2)] + desired + text[match.end(2):]


def stage_original_configs(stage, payload, model_aliases, report):
    models = aliases(model_aliases)
    root = payload / 'system/odm/etc/oneplus13disp'
    paths = sorted(path for path in root.iterdir() if path.is_file())
    if len(paths) != 14:
        raise ValueError('Original calibrated display contract expects 14 root resources')
    for path in paths:
        origin = path.relative_to(payload).as_posix()
        source(stage, payload, origin)
        ET.parse(path)
        data = path.read_bytes()
        if path.name == 'multimedia_display_feature_config.xml':
            existing = current(stage, 'odm/etc/' + path.name)
            desired = '0'
            if existing.is_file():
                nodes = list(ET.parse(existing).getroot().iter('predictComposition'))
                if len(nodes) != 1 or (nodes[0].text or '').strip() not in ('0', '1'):
                    raise ValueError('Current composition setting is ambiguous')
                desired = nodes[0].text.strip()
            module_value = next(ET.fromstring(data).iter('predictComposition')).text.strip()
            data = preserve_composition(data.decode('utf-8'), desired).encode('utf-8')
            report['decisions'].append({'resource': origin, 'field': 'predictComposition',
                                        'module': module_value, 'candidate': desired,
                                        'reason': 'Keep current composition behavior; this flag is unrelated to brightness/CWB'})
        targets = ['odm/etc/oneplus13disp/' + path.name]
        targets.extend('odm/etc/oneplus13disp/model_aliases/' + model + '/' + path.name for model in models)
        for target in targets:
            stage_file(stage, target, data, 'Original calibrated panel/display resource contract', report, origin)
    profile = source(stage, payload, 'system/system_ext/etc/fusionlight_profile/fusionlight_Main_1_3.json')
    model = json.loads(profile.read_text())
    common = model.get('CommonConfig', {})
    if common.get('CWBSupported') is not True:
        raise ValueError('Native FusionLight profile must enable CWB')
    for target in ['system_ext/etc/fusionlight_profile/fusionlight_Main_1_3.json',
                   *['system_ext/etc/fusionlight_profile/' + value + '/fusionlight_Main_1_3.json' for value in models]]:
        stage_file(stage, target, profile, 'OnePlus calibrated native RGB/CWB fusion model', report,
                   profile.relative_to(payload).as_posix())
    for name in ('display_brightness_config_common.xml', 'display_brightness_config_default.xml', 'sys_sensor_config.xml'):
        path = source(stage, payload, 'system/system_ext/etc/' + name)
        ET.parse(path)
        stage_file(stage, 'system_ext/etc/' + name, path,
                   'Original framework brightness/sensor resource contract', report, path.relative_to(payload).as_posix())
    for relative in ('odm/etc/display/qdcm_calib_data_AA569_P_3_A0019_dsc_cmd_mode_panel.json',
                     'odm/etc/displaycolorfeaturecfg.xml'):
        path = source(stage, payload, 'system/' + relative)
        stage_file(stage, relative, path, 'Original calibrated panel color data required by native display chain',
                   report, path.relative_to(payload).as_posix())
    report['model_aliases'] = models
    report['decisions'].extend([
        {'resource': 'display_brightness_app_list.xml', 'decision': 'module-original',
         'reason': 'Keep package animator contract; two newer ColorOS-only flags are absent in this revision'},
        {'resource': 'display_brightness_config_common.xml', 'decision': 'module-original',
         'reason': 'Selected table31 is stock-identical; unselected table52 and two game entries differ'},
        {'resource': 'fusionlight_Main_1_3.json', 'field': 'ScreenshotMatchImproveSupported',
         'stock': True, 'module': False, 'decision': 'module-original',
         'reason': 'The only calibrated profile difference; native runtime must validate screenshot timing'},
    ])


def property_values(text, keys=None):
    result = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if '=' not in line:
            if keys is not None:
                continue
            raise ValueError('Malformed property fragment')
        key, value = map(str.strip, line.split('=', 1))
        if keys is not None and key not in keys:
            continue
        if key in result or not key or not value:
            raise ValueError('Duplicate/empty property: ' + key)
        result[key] = value
    return result


def stage_properties(stage, payload, report, decisions=None):
    fragment = source(stage, payload, 'system.prop')
    props = property_values(fragment.read_text())
    decisions = decisions or {}
    if any(key not in props or value not in ('module', 'current') for key, value in decisions.items()):
        raise ValueError('Unknown property integration decision')
    existing = {}
    for partition in (stage.system, 'system_ext', 'product', 'vendor', 'odm'):
        for filename in ('build.prop', 'etc/build.prop'):
            rel = partition + '/' + filename
            path = current(stage, rel)
            if path.is_file():
                values = property_values(path.read_text(), props)
                existing[rel] = {key: value for key, value in values.items() if key in props}
    modifications = {}
    for key, value in props.items():
        found = [{'path': rel, 'value': rows[key]} for rel, rows in existing.items() if key in rows]
        # The official Fusion graph needs no new package brightness property.
        # Known consumers either already have the correct value or control
        # Gallery HDR/FOD. Unobserved flags cannot enable missing controllers.
        decision = decisions.get(key, 'current')
        row = {'key': key, 'module': value, 'current': found, 'decision': decision}
        if decision == 'current':
            row['status'] = 'already-equal' if found and all(item['value'] == value for item in found) else 'retained-current'
            row['reason'] = ('Retain current brightness property; consumer audit in property-consumers.md'
                             if key in BRIGHTNESS_KEYS else
                             'HDR/unrelated prop is not newly enabled by this brightness integration')
        else:
            targets = [item['path'] for item in found]
            if not targets:
                preferred = 'vendor/build.prop' if key.startswith(('vendor.', 'ro.vendor.')) else stage.system + '/build.prop'
                targets = [preferred] if preferred in existing else []
            if not targets:
                row['status'] = 'missing-target-skipped'
                stage.warnings.append('缺少属性目标，跳过 ' + key)
            else:
                row['status'] = 'already-equal' if found and all(item['value'] == value for item in found) else 'merged-module'
                for rel in targets:
                    if existing[rel].get(key) != value:
                        modifications.setdefault(rel, {})[key] = value
        report['properties'].append(row)
    for rel, selected in modifications.items():
        data = current(stage, rel).read_bytes()
        stage.file(rel, data, 'Merge audited brightness contract using framework property API')
        file = stage.output / ('native-fusion-props-' + rel.replace('/', '_'))
        file.write_text(''.join(key + '=' + value + '\n' for key, value in sorted(selected.items())))
        stage.framework('merge_prop_file "$2" "$3"\n', file, stage.files[rel]['candidate'])


def resources_module(stage):
    path = regular(stage.port / 'features/oplus_displayfeature_bridge/native_stack/resources.py')
    spec = importlib.util.spec_from_file_location('native_fusion_current_resource_tools', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def dump_inventory(text):
    """Resource IDs/flags/configuration remain exact; only selected values vary."""
    headers, values, key = [], {}, None
    for line in text.splitlines():
        if line.startswith('    resource '):
            name = line.split()[2]
            if name in values:
                raise ValueError('Duplicate resource dump name: ' + name)
            values[name] = {'header': line, 'values': []}
            key = name
        elif line.startswith('      ') and key is not None:
            values[key]['values'].append(line)
        else:
            headers.append(line)
            key = None
    return headers, values


def patch_decoded_values(root, values):
    root = Path(root)
    original = ET.parse(root / 'AndroidManifest.xml').getroot()
    overlays = original.findall('overlay')
    if len(overlays) != 1 or overlays[0].get(ANDROID + 'targetPackage') != 'android':
        raise ValueError('Brightness carrier must target android')
    if overlays[0].get(ANDROID + 'resourcesMap'):
        raise ValueError('Explicit brightness resourcesMap needs a reviewed mapping rule')
    selected = {node.get('name'): node for node in ET.parse(regular(values)).getroot()}
    if selected.keys() != BRIGHTNESS_RESOURCES:
        raise ValueError('Brightness resource payload must contain exactly the audited 24 names')
    edits, found, contracts = {}, set(), {}
    for path in sorted((root / 'res').glob('values*/*.xml')):
        before = regular(path).read_text(encoding='utf-8')
        tree = ET.fromstring(before)
        after = before
        seen = set()
        for node in tree:
            name = node.get('name')
            if node.tag == 'public' or name not in selected:
                continue
            if name in seen or (node.tag != selected[name].tag and {node.tag, selected[name].tag} != {'array', 'integer-array'}):
                raise ValueError('Duplicate/incompatible brightness definition: ' + name)
            seen.add(name)
            found.add(name)
            contracts.setdefault(name, []).append(path.parent.name)
            if semantic(node) == semantic(selected[name]):
                continue
            tag = node.tag
            pattern = re.compile(r'<' + re.escape(tag) + r'\b(?=[^>]*\bname=["\x27]'
                                 + re.escape(name) + r'["\x27])[^>]*?(?:/\s*>|>.*?</' + re.escape(tag) + r'\s*>)', re.S)
            matches = list(pattern.finditer(after))
            if len(matches) != 1:
                raise ValueError('Brightness resource serialization is ambiguous: ' + name)
            match = matches[0]
            new = copy.deepcopy(selected[name])
            new.tail = None
            after = after[:match.start()] + ET.tostring(new, encoding='unicode') + after[match.end():]
        left, right = ET.fromstring(before), ET.fromstring(after)
        for tree in (left, right):
            for node in tree:
                if node.tag != 'public' and node.get('name') in selected:
                    name = node.get('name')
                    node.clear()
                    node.set('name', name)
        if semantic(left) != semantic(right):
            raise ValueError('Unrelated decoded resource changed: ' + str(path))
        if before != after:
            edits[path] = (before, after)
    if found != BRIGHTNESS_RESOURCES:
        raise ValueError('Current brightness carrier lacks expected resource names: ' + ', '.join(sorted(BRIGHTNESS_RESOURCES - found)))
    if any(items != ['values'] for items in contracts.values()):
        raise ValueError('Qualified/duplicate brightness resources need explicit current-input review')
    return edits


def stage_resource_overlay(stage, payload, report, values=None):
    values = stage.observe_external(regular(values or Path(__file__).with_name('brightness_values.xml')))
    helper = resources_module(stage)
    out = stage.output / 'native-fusion-resources'
    commands = helper.Commands(stage.port, out / 'logs')
    with tempfile.TemporaryDirectory(prefix='native-fusion-resources-') as directory:
        temporary = Path(directory)
        jar = commands.shell('resolve-apktool', 'tool="${PORT_APKTOOL_JAR:-}"\n'
                             'if [[ -z "$tool" ]]; then\n'
                             '  toolchain_resolve_apktool\n'
                             '  tool="${_port_toolchain_paths[apktool]:-}"\n'
                             'fi\n'
                             '[[ "$tool" == *.jar && -f "$tool" ]]\nprintf "%s\\n" "$tool"\n').strip()
        regular(jar)
        aapt_entry = 'prebuilt/windows/aapt2.exe' if os.name == 'nt' else 'prebuilt/linux/aapt2'
        aapt = temporary / ('aapt2.exe' if os.name == 'nt' else 'aapt2')
        with zipfile.ZipFile(jar) as archive:
            aapt.write_bytes(archive.read(aapt_entry))
        aapt.chmod(0o755)
        carriers = []
        overlay_paths, _ = helper.candidate_paths(stage.project)
        for index, path in enumerate(overlay_paths):
            relative = path.relative_to(stage.project).as_posix()
            stage.target(relative)
            effective = current(stage, relative)
            manifest = commands.run('manifest-' + str(index), [aapt, 'dump', 'xmltree', '--file', 'AndroidManifest.xml', effective])
            if re.search(r'\bpackage="android\.aosp\.overlay"', manifest):
                carriers.append((relative, effective))
        if not carriers:
            stage.warnings.append('缺少当前 AOSP 亮度 overlay；仅跳过资源子步骤')
            report['overlay'] = {'status': 'missing-current-carrier-skipped'}
            return
        if len(carriers) != 1:
            raise ValueError('Current android.aosp.overlay carrier is ambiguous')
        relative, carrier = carriers[0]
        decoded = temporary / 'decoded'
        commands.shell('decode', 'apk_patcher_resolve_apktool\n'
                       '"${APK_PATCHER_APKTOOL_COMMAND[@]}" d -f -s -o "$2" "$3"\n', decoded, carrier)
        edits = patch_decoded_values(decoded, values)
        report['overlay'] = {'target': relative, 'resource_names': sorted(BRIGHTNESS_RESOURCES),
                             'changed': bool(edits), 'rom_binary_replacement': False,
                             'current_input_decoded': True}
        if not edits:
            report['overlay']['status'] = 'already-patched'
            return
        patch = []
        for path, (before, after) in edits.items():
            patch.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                             fromfile='a/' + path.relative_to(decoded).as_posix(),
                                             tofile='b/' + path.relative_to(decoded).as_posix()))
            path.write_text(after, encoding='utf-8')
        (out / 'brightness-resources.patch').write_text(''.join(patch), encoding='utf-8')
        rebuilt = temporary / 'rebuilt.apk'
        commands.shell('build', 'apk_patcher_resolve_apktool\n'
                       '"${APK_PATCHER_APKTOOL_COMMAND[@]}" b -o "$2" "$3"\n', rebuilt, decoded)
        final = temporary / 'final'
        final.mkdir()
        with zipfile.ZipFile(carrier) as archive:
            file_resources = any(name.startswith('res/') for name in archive.namelist())
        if file_resources:
            commands.run('resource-paths', [sys.executable, '-B', stage.port / 'tools/apk_resource_paths.py', carrier,
                                          rebuilt, carrier, final / 'resources.arsc', out / 'resource-paths.json', jar])
        else:
            with zipfile.ZipFile(rebuilt) as archive:
                (final / 'resources.arsc').write_bytes(archive.read('resources.arsc'))
        with zipfile.ZipFile(carrier) as archive:
            table, restored = helper.preserve_visibility(archive.read('resources.arsc'), (final / 'resources.arsc').read_bytes())
        (final / 'resources.arsc').write_bytes(table)
        candidate = temporary / 'candidate.apk'
        shutil.copyfile(carrier, candidate)
        commands.shell('finalize', '''cd -- "$2"
zip -q -0 "$3" resources.arsc
printf '%s\\n' resources.arsc > changed.entries
apk_patcher_compare_contract "$4" "$3" changed.entries
apk_patcher_resolve_zipalign
"$APK_PATCHER_ZIPALIGN_COMMAND" -f -P 16 4 "$3" aligned.apk
python3 "$1/tools/apk_signing_block.py" extract "$4" signing.before
python3 "$1/tools/apk_signing_block.py" insert aligned.apk signing.before
apk_patcher_compare_contract "$4" aligned.apk changed.entries
cp --attributes-only --preserve=all -- "$4" aligned.apk
cp --preserve=all -- aligned.apk "$3"
''', final, candidate, carrier)
        with zipfile.ZipFile(carrier) as original, zipfile.ZipFile(candidate) as result:
            changed = [name for name in original.namelist() if original.read(name) != result.read(name)]
            if changed != ['resources.arsc']:
                raise ValueError('Unexpected brightness APK changed members: ' + repr(changed))
        old = commands.run('current-final-dump', [aapt, 'dump', 'resources', carrier])
        new = commands.run('candidate-final-dump', [aapt, 'dump', 'resources', candidate])
        reference = source(stage, payload, 'system/product/overlay/AospFrameworkResOverlay.apk')
        expected = commands.run('payload-value-reference', [aapt, 'dump', 'resources', reference])
        old_head, old_values = dump_inventory(old)
        new_head, new_values = dump_inventory(new)
        _, expected_values = dump_inventory(expected)
        selected = {name for name in old_values if name.split('/', 1)[-1] in BRIGHTNESS_RESOURCES}
        if len(selected) != 24 or old_head != new_head or old_values.keys() != new_values.keys():
            raise ValueError('Brightness resource inventory changed')
        for name, entry in old_values.items():
            if entry['header'] != new_values[name]['header']:
                raise ValueError('Brightness resource IDs/flags changed: ' + name)
            if name in selected:
                if new_values[name]['values'] != expected_values[name]['values']:
                    raise ValueError('Brightness value differs from audited original: ' + name)
            elif entry['values'] != new_values[name]['values']:
                raise ValueError('Unrelated APK resource changed: ' + name)
        stage_file(stage, relative, candidate, 'Patch the current AOSP overlay with the audited 24 brightness resources', report,
                   'current APK + audited brightness values')
        stage.invalidate_compiled_carrier(relative)
        report['overlay'].update(status='passed-static-resource-contract', changed_entries=changed,
                                 visibility_flags_restored=restored, unrelated_resource_values_preserved=True,
                                 pipeline='repository Apktool; resources.arsc only; zipalign; original Signing Block')


def stage_assist_overlay(stage, payload, report):
    """Existing framework target and type are verified afresh, without old IDs."""
    helper = resources_module(stage)
    commands = helper.Commands(stage.port, stage.output / 'native-fusion-assist/logs')
    name = 'config_brightness_useassistsensor'
    targets = sorted((stage.project / 'system_ext/framework').rglob('*.apk'))
    matched = []
    for index, target in enumerate(targets):
        regular(target)
        relative = target.relative_to(stage.project).as_posix()
        target = current(stage, relative)
        manifest = commands.run('manifest-' + str(index), ['aapt2', 'dump', 'xmltree', '--file', 'AndroidManifest.xml', target])
        if not re.search(r'\bpackage="com\.miui\.rom"', manifest):
            continue
        dump = commands.run('resources-' + str(index), ['aapt2', 'dump', 'resources', target])
        rows = re.findall(r'^    resource 0x[0-9a-fA-F]+ (\S+)', dump, re.M)
        found = [value for value in rows if value.split('/', 1)[-1] == name]
        if found != ['bool/' + name]:
            raise ValueError('Current com.miui.rom assist-sensor bool is missing or incompatible')
        matched.append(relative)
    if not matched:
        stage.warnings.append('缺少 com.miui.rom framework 资源；跳过辅助光感 overlay')
        report['assist_overlay'] = {'status': 'missing-target-skipped'}
        return
    if len(matched) != 1:
        raise ValueError('Current com.miui.rom resource carrier is ambiguous')
    member = 'system/product/overlay/MioOp13AssistSensorOffOverlay.apk'
    path = source(stage, payload, member)
    manifest = commands.run('payload-manifest', ['aapt2', 'dump', 'xmltree', '--file', 'AndroidManifest.xml', path])
    if helper.manifest_target(manifest) != 'com.miui.rom':
        raise ValueError('Assist overlay targets an unexpected package')
    dump = commands.run('payload-resources', ['aapt2', 'dump', 'resources', path])
    _, resources = dump_inventory(dump)
    if list(resources) != ['bool/' + name] or resources['bool/' + name]['values'] != ['      () false']:
        raise ValueError('Assist overlay is not the audited one-bool false resource contract')
    with zipfile.ZipFile(path) as archive:
        if any(re.fullmatch(r'classes\d*\.dex', name) or name.startswith('lib/') for name in archive.namelist()):
            raise ValueError('Assist overlay unexpectedly contains executable code')
    target = member.removeprefix('system/')
    stage_file(stage, target, path, 'Disable unsupported Xiaomi auxiliary ALS using a verified one-bool overlay', report, member)
    report['assist_overlay'] = {'status': 'passed-static-target-contract', 'target_package': 'com.miui.rom',
                                'framework': matched[0], 'target_resource': 'bool/' + name,
                                'candidate': False, 'code': False}


def stage_configuration(stage, payload, panel_ids, model_aliases=(), property_decisions=None,
                        patch_apk_resources=True, brightness_values=None):
    """Return a reviewable plan; caller must finish metadata/validate/install.

    ``panel_ids`` comes from the device entry's validated hardware parameters.
    ``model_aliases`` comes from the immutable PORT_SOURCE_DEVICE identity.
    Native SensorService, HAL selection, hooks and init are deliberately owned
    by the native integration, which must disable the previous custom CWB owner.
    """
    payload = Path(payload).absolute()
    if any(path.is_symlink() for path in (payload, *payload.parents)) or not payload.is_dir():
        raise ValueError('Expected regular extracted payload directory')
    report = {'schema': 1, 'files': [], 'properties': [], 'decisions': [],
              'project_written': False, 'device_operations': False, 'complete': False,
              'runtime_verified': False, 'stock_rom_apk_jar_so_replaced': False}
    try:
        stage_ddc(stage, payload, panel_ids, report)
        stage_original_configs(stage, payload, model_aliases, report)
        stage_properties(stage, payload, report, property_decisions)
        if patch_apk_resources:
            stage_resource_overlay(stage, payload, report, brightness_values)
            stage_assist_overlay(stage, payload, report)
        report['decisions'].extend([
            {'resource': 'displayconfig/.replace', 'decision': 'not-translated',
             'reason': 'Magisk directory hiding must not delete unrelated ROM display configurations'},
            {'resource': 'media_codecs*.xml', 'decision': 'retain-current',
             'reason': 'Current DV decoder/encoder declarations are equivalent; package removes AV1 data and duplicates current DV includes'},
            {'resource': 'dolby_vision.cfg', 'decision': 'retain-current',
             'reason': 'Corresponding active configurations are already identical; existing HDR was device-tested'},
            {'resource': 'vendor/etc/sensors/hals.conf', 'decision': 'native-owner-required',
             'reason': 'Package refers to an absent qsh_wrapper SO; native integration must preserve current hardware HAL selection'},
            {'resource': 'CWB owner', 'decision': 'native-owner-required',
             'reason': 'Native FusionLight and previous custom compensation must not both correct the same lux'},
            {'resource': 'thermal/LTPO policy', 'decision': 'no-new-controller',
             'reason': 'Original calibrated data is retained; no added thermal or refresh-policy controller'},
        ])
        report['complete'] = True
    except (OSError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as error:
        report['error'] = str(error)
        raise
    finally:
        stage.output.mkdir(parents=True, exist_ok=True)
        (stage.output / 'native-fusion-config.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report
