"""Small, current-input text patches; preserve unrelated bytes and reject ambiguity."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

EXPERT = {
    'support_simplified_colormode': ('bool', 'false'),
    'screen_effect_supported': ('integer', '7'),
    'support_display_expert_mode': ('bool', 'true'),
    'need_remove_expert_primary': ('bool', 'true'),
    'need_remove_expert_bright': ('bool', 'true'),
}
for key, values in {
    'gamut': (3, 2, 3), 'RGB': (255, 50, 255), 'hue': (0, -180, 180),
    'saturation': (0, -50, 50), 'value': (0, -255, 255),
    'contrast': (0, -100, 100), 'gamma': (220, 170, 270),
}.items():
    for suffix, value in zip(('default', 'min', 'max'), values):
        EXPERT['expert_' + key + '_' + suffix] = ('integer', str(value))

STOCK_STC = ('libsnapdragoncolor-qdcm.so', 'libPanelChaplin.so',
             'libdisplaycolorfeature.so', 'libclstc_color_feature.so')
OWN_STC = 'libop13_stc_candidate.so'
PROPS = {'ro.sf.support_privacy_shield': 'false',
         'ro.display.enable_pwm_switch': 'false',
         'debug.op13.color.unified_host': 'true'}


def mask_comments(text):
    return re.sub(r'<!--.*?-->', lambda m: ' ' * len(m[0]), text, flags=re.S)


def features(text):
    root = ET.fromstring(text)
    if root.tag != 'features':
        raise ValueError('Expected a features XML')
    after = text
    for key, (tag, value) in EXPERT.items():
        nodes = [n for n in root.iter() if n.get('name') == key]
        if len(nodes) > 1 or (nodes and (nodes[0] not in list(root)
                                       or nodes[0].tag != tag or len(nodes[0]))):
            raise ValueError('Duplicate or incompatible feature: ' + key)
        if nodes:
            pattern = r'<' + tag + r'\b(?=[^>]*\bname\s*=\s*([\"\x27])' + re.escape(key) + r'\1)[^>]*>(?P<value>[^<]*)</' + tag + '>'
            matches = list(re.finditer(pattern, mask_comments(after)))
            if len(matches) != 1:
                raise ValueError('Cannot uniquely locate feature: ' + key)
            m = matches[0]
            old = after[m.start('value'):m.end('value')]
            replacement = re.sub(r'\S(?:.*\S)?', value, old, flags=re.S) if old.strip() else value
            after = after[:m.start('value')] + replacement + after[m.end('value'):]
        else:
            ending = list(re.finditer(r'</features\s*>', mask_comments(after)))
            if len(ending) != 1:
                raise ValueError('Cannot locate features closing element')
            pos = ending[0].start()
            newline = '\r\n' if '\r\n' in text else '\n'
            after = after[:pos] + f'    <{tag} name="{key}">{value}</{tag}>' + newline + after[pos:]
    ET.fromstring(after)
    return after


def stc(text):
    root = ET.fromstring(text)
    if root.tag != 'StcLibraries' or any(n.tag != 'Library' for n in root):
        raise ValueError('Unknown STC configuration structure')
    libs = list(root)
    expected = list(STOCK_STC)
    names = [n.findtext('Name') for n in libs]
    orders = [n.findtext('ProcessingOrder') for n in libs]
    if names == expected + [OWN_STC] and orders == ['1', '2', '3', '4', '5']:
        return text
    if names != expected or orders != ['1', '2', '3', '4']:
        raise ValueError('STC order or library conflict; refusing to reorder current libraries')
    matches = list(re.finditer(r'</StcLibraries\s*>', mask_comments(text)))
    if len(matches) != 1:
        raise ValueError('Cannot uniquely locate STC closing element')
    newline = '\r\n' if '\r\n' in text else '\n'
    addition = newline.join(['    <Library>', f'      <Name>{OWN_STC}</Name>',
                             '      <ProcessingOrder>5</ProcessingOrder>', '    </Library>', ''])
    pos = matches[0].start()
    return text[:pos] + addition + text[pos:]


def service_rc(text):
    """Remove only proved Xiaomi-only endpoints; keep other current service options."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() and not line[0].isspace()
              and not line.lstrip().startswith('#')]
    sections = [(start, starts[j+1] if j+1 < len(starts) else len(lines)) for j, start in enumerate(starts)]
    target = [s for s in sections if lines[s[0]].strip().split()[:2] == ['service', 'vendor.displayfeatureaidl-hal']]
    if len(target) != 1:
        raise ValueError('Expected one Xiaomi AIDL display service')
    head = lines[target[0][0]].strip().split()
    if head != ['service', 'vendor.displayfeatureaidl-hal', '/vendor/bin/hw/vendor.xiaomi.hardware.displayfeature_aidl-service']:
        raise ValueError('Unexpected display service executable or arguments')
    drops = set()
    for start, end in sections:
        if lines[start].strip() == 'service displayfeature /vendor/bin/displayfeature':
            executable = [l.strip() for l in lines[start+1:end] if l.strip() and not l.lstrip().startswith('#')]
            if any(l not in ('class late_start', 'user root', 'group root') for l in executable):
                raise ValueError('Unknown legacy displayfeature service options')
            drops.update(range(start, end))
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped == 'onrestart restart displayfeature':
            drops.add(i)
        if stripped.startswith(('chown ', 'chmod ')):
            path = stripped.split()[-1]
            if path.startswith('/sys/class/mi_display/') or path in (
                '/sys/devices/virtual/graphics/fb0/hist_event', '/sys/class/drm/card0-DSI-1/mipi_reg',
                '/sys/kernel/tracing/events/sde/tracing_mark_write/enable'):
                drops.add(i)
    start, end = target[0]
    interface = 'interface aidl vendor.xiaomi.hardware.displayfeature_aidl.IDisplayFeature/default'
    interfaces = [line.strip() for line in lines[start+1:end] if line.strip().startswith('interface ')]
    if interfaces and interfaces != [interface]:
        raise ValueError('Conflicting AIDL interface in current RC')
    if not interfaces:
        lines[start] += '    ' + interface + ('\r\n' if '\r\n' in text else '\n')
    return ''.join(line for i, line in enumerate(lines) if i not in drops)


def property_rows(text, keys):
    rows = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#') or '=' not in line:
            continue
        key, value = map(str.strip, line.split('=', 1))
        if key in keys:
            if key in rows:
                raise ValueError('Duplicate managed property: ' + key)
            rows[key] = value
    return rows
