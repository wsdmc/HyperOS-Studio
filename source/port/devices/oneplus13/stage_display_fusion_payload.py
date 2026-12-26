"""Select the audited official Fusion inputs from an extracted brightness package.

No phone, ROM project, hashes, whole-system backups, or old main libraries.
Only known package members are copied into the distributable device sources.
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import struct
import xml.etree.ElementTree as ET
import zipfile


PRIVATE = (
    'libsensorserviceextimpl.so', 'libcwb_client.so', 'libguiextimpl.so',
    'libocenter.so', 'libostatslog.so', 'libprotobuf-cpp-lite.so',
    'libsilibBals.so', 'ocenter-aidl-cpp.so', 'silibBalsCorr_v44_rm.so',
    'vendor.oplus.hardware.cwb-V2-ndk.so', 'vendor.oplus.hardware.cwb@1.0.so',
    'vendor.oplus.hardware.displaypanelfeature-V1-ndk.so',
    'vendor.oplus.hardware.displaypanelfeature@1.0.so',
    'vendor.oplus.hardware.oplusSensor-V1-ndk.so',
    'vendor.oplus.hardware.oplusSensor@1.0.so',
)
PANEL = (
    'display_apollo_list_AA569_P_3_A0019_dsc_cmd_mode_panel.xml',
    'display_brightness_app_list.xml', 'display_brightness_config_P_3.xml',
    'display_dbvgain_config_AA569_P_3_A0019_dsc_cmd_mode_panel.xml',
    'display_dbvgain_config_v2_AA569_P_3_A0019_dsc_cmd_mode_panel.xml',
    'display_demura_config_AA569_P_3_A0019_dsc_cmd_mode_panel.xml',
    'display_demura_config_v2_AA569_P_3_A0019_dsc_cmd_mode_panel.xml',
    'multimedia_display_brightness_config.xml', 'multimedia_display_demura_config.xml',
    'multimedia_display_feature_config.xml', 'multimedia_display_trackpoint_config.xml',
    'multimedia_display_uir_config.xml', 'multimedia_display_voltage_limit.xml',
    'p_3_a0019_sensor_lock.xml',
)


def inputs():
    rows = []
    for name in PRIVATE:
        path = 'system/system_ext/lib64/' + ('' if name == 'libsensorserviceextimpl.so' else 'op13/') + name
        rows.append((path, 'private-native', 'Official Fusion algorithm/interface dependency; rename and audit before installation'))
    for name in PANEL:
        rows.append(('system/odm/etc/oneplus13disp/' + name, 'panel-configuration',
                     'Calibrated panel resource; aliases generated from current device identity'))
    rows += [
        ('system/product/etc/displayconfig/display_id_4630946756802996883.xml', 'calibrated-ddc',
         'Complete OnePlus 13 4675-point calibration; generate both physical/stable/port aliases'),
        ('system/system_ext/etc/display_brightness_config_common.xml', 'brightness-configuration', 'Original brightness configuration contract'),
        ('system/system_ext/etc/display_brightness_config_default.xml', 'brightness-configuration', 'Original default brightness contract'),
        ('system/system_ext/etc/sys_sensor_config.xml', 'sensor-configuration', 'Original sensor configuration consumed by official fusion library'),
        ('system/system_ext/etc/fusionlight_profile/fusionlight_Main_1_3.json', 'fusion-profile', 'Original RGB/CWB calibrated fusion model'),
        ('system/odm/etc/display/qdcm_calib_data_AA569_P_3_A0019_dsc_cmd_mode_panel.json', 'panel-color', 'Original panel color calibration required by display/CWB'),
        ('system/odm/etc/displaycolorfeaturecfg.xml', 'panel-color', 'Original calibrated display color feature contract'),
        ('system/product/overlay/AospFrameworkResOverlay.apk', 'resource-reference-apk', 'Value reference only; current ROM APK must be patched on site'),
        ('system/product/overlay/MioOp13AssistSensorOffOverlay.apk', 'new-resource-only-overlay', 'One bool false overlay, validated against current com.miui.rom'),
        ('system.prop', 'property-fragment', 'Audited brightness props; retain current HDR and unrelated properties'),
    ]
    return rows


def plain(path, directory=False):
    path = Path(path).absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError('Symlink sources/output are not supported')
    if directory and not path.is_dir():
        raise ValueError('Expected extracted input directory')
    if not directory and not path.is_file():
        raise ValueError('Missing selected input: ' + str(path))
    return path


def check_member(path, kind):
    data = path.read_bytes()
    if kind == 'private-native':
        if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<H', data, 18)[0] != 183:
            raise ValueError('Selected native library is not AArch64 LE ELF')
    elif path.suffix == '.xml':
        root = ET.fromstring(data)
        if kind == 'calibrated-ddc':
            points = root.findall('screenBrightnessMap/point')
            if root.tag != 'displayConfiguration' or len(points) != 4675 or len(root.findall('autoBrightness/luxToBrightnessMapping/map/point')) < 80:
                raise ValueError('Selected DDC is not the complete calibrated source')
    elif path.suffix == '.json':
        document = json.loads(data)
        if kind == 'fusion-profile' and document.get('CommonConfig', {}).get('CWBSupported') is not True:
            raise ValueError('Selected Fusion profile does not enable CWB')
    elif path.suffix == '.apk':
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if any(name.startswith(('classes', 'lib/')) for name in names):
                raise ValueError('Selected resource APK unexpectedly contains executable code')
            if not {'AndroidManifest.xml', 'resources.arsc'}.issubset(names):
                raise ValueError('Selected APK lacks its resource contract')
    elif kind == 'property-fragment':
        data.decode('utf-8')
    return data


def stage_payload(extracted, output):
    extracted = plain(extracted, True)
    output = Path(output).absolute()
    if output.is_relative_to(extracted) or extracted.is_relative_to(output):
        raise ValueError('Input/output must be separate trees')
    if any(part.is_symlink() for part in (output, *output.parents)):
        raise ValueError('Output symlink is unsupported')
    planned = []
    for relative, kind, purpose in inputs():
        source = plain(extracted / relative)
        data = check_member(source, kind)
        planned.append((relative, data, kind, purpose))
    expected = {relative for relative, _, _, _ in planned} | {'manifest.json'}
    if output.exists():
        extras = [path.relative_to(output).as_posix() for path in output.rglob('*') if path.is_file()
                  and path.relative_to(output).as_posix() not in expected]
        if extras:
            raise ValueError('Output contains nonselected files; refusing mixed payload')
    manifest = {'schema': 1, 'payload_kind': 'official-fusion-minimal-input',
                'members': [], 'native_library_count': len(PRIVATE), 'panel_resource_count': len(PANEL),
                'current_rom_main_libraries_included': False, 'hashes_computed': False,
                'input_absolute_path_recorded': False, 'phone_operations': False,
                'installable_as_module': False, 'consumer': 'native_stack/native_fusion',
                'contract': ['Current ROM APK/JAR/SO main components are patched from current input.',
                             'Private official dependencies must pass symbol/version/relocation and finite ABI audits.',
                             'Generate panel aliases and fusion ALS selection from the current device entry.',
                             'Do not install the reference AOSP APK over the current ROM APK.']}
    for relative, data, kind, purpose in planned:
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest['members'].append({'input_relative_path': relative, 'payload_relative_path': relative,
                                    'bytes': len(data), 'kind': kind, 'purpose': purpose})
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path, help='Extracted automatic brightness package root')
    parser.add_argument('--output', type=Path, default=Path(__file__).parent / 'sources/display_fusion')
    arguments = parser.parse_args()
    manifest = stage_payload(arguments.input, arguments.output)
    print(json.dumps({'files':len(manifest['members']), 'bytes':sum(row['bytes'] for row in manifest['members']),
                      'output': str(arguments.output), 'current_rom_main_libraries_included':False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
