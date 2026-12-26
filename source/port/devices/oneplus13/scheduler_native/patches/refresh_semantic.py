"""Locate battery-saver refresh behavior from strings and call relationships."""
from pathlib import Path
import re

METHOD = re.compile(r'(?ms)^\.method [^\n]+\n.*?^\.end method')
KEYS = ('user_refresh_rate', 'peak_refresh_rate', 'miui_refresh_rate')
MARK = 'scheduler-preserve-refresh-r6'


def signature(method):
    return method.splitlines()[0].split()[-1]


def instructions(method):
    body = re.sub(r'(?ms)^\s*\.annotation\b.*?^\s*\.end annotation[^\n]*', '', method)
    return [line.split('#', 1)[0].strip() for line in body.splitlines()[1:]
            if line.strip() and not line.lstrip().startswith(('.', '#'))]


def identify(text):
    owner = re.search(r'(?m)^\.class .* (L[^;]+;)$', text)[1]
    methods = list(METHOD.finditer(text))
    writers = [m for m in methods if all('"'+key+'"' in m[0] for key in KEYS)
               and '->putInt(' in m[0]]
    if len(writers) != 1:
        raise ValueError('Battery-saver refresh writer is not uniquely located')
    enter = [m for m in methods if 'PowerMode enterPowerMode currentRefreshRate' in m[0]]
    leave = [m for m in methods if 'PowerMode leavePowerMode lastRefreshRate' in m[0]]
    if not enter and not leave:
        # Smali comments are stripped by assembly. Recognize a decoded patched
        # APK by retained writer/config behavior and the three inert callbacks.
        anchors = ('dc_backlight_fps_incompatible', 'ro.vendor.fps.switch.default', 'fpsList')
        callbacks = [m for m in methods if m[0].splitlines()[0].startswith('.method public ')
                     and re.search(r'\(Landroid/content/Context;(?:L[^;]+;)?\)V$', signature(m[0]))]
        sigs = [signature(m[0]).split('(', 1)[1] for m in callbacks]
        if (all('"'+key+'"' in text for key in anchors) and len(callbacks) == 3
                and sigs.count('Landroid/content/Context;)V') == 2
                and all(instructions(m[0]) == ['return-void'] for m in callbacks)):
            return owner, callbacks, True
        raise ValueError('Refresh callbacks changed or partially patched')
    if len(enter) != 1 or len(leave) != 1:
        raise ValueError('Battery saver entry/exit not uniquely located')
    if not re.search(r'const(?:/16)?\s+\w+,\s*0x3c\b', enter[0][0]):
        raise ValueError('Expected 60 Hz battery-saver entry missing')
    if not re.search(r'\(Landroid/content/Context;L[^;]+;\)V$', signature(enter[0][0])):
        raise ValueError('Battery-saver entry signature changed')
    writer_ref = owner + '->' + signature(writers[0][0])
    if not all(writer_ref in m[0] for m in enter + leave):
        raise ValueError('Refresh entry/exit do not call located settings writer')
    entry_ref = owner + '->' + signature(enter[0][0])
    wrappers = [m for m in methods if entry_ref in m[0]
                and re.search(r'\(Landroid/content/Context;\)V$', signature(m[0]))]
    if len(wrappers) != 1:
        raise ValueError('Battery-saver entry wrapper changed')
    return owner, enter + leave + wrappers, False


def analyze(decoded):
    candidates = []
    for path in Path(decoded).glob('smali*/**/*.smali'):
        text = path.read_text(encoding='utf-8')
        selectors = ('dc_backlight_fps_incompatible', 'ro.vendor.fps.switch.default', 'fpsList')
        if (all('"'+key+'"' in text for key in KEYS)
                and ('"LowFpsPowerMode"' in text or all('"'+key+'"' in text for key in selectors))):
            candidates.append((path, text))
    if len(candidates) != 1:
        raise ValueError('Battery-saver refresh class not uniquely located')
    path, before = candidates[0]
    owner, methods, already = identify(before)
    after = before
    if not already:
        for method in sorted(methods, key=lambda m: m.start(), reverse=True):
            replacement = method[0].splitlines()[0] + '\n    .locals 0\n    # ' + MARK + '\n    return-void\n.end method'
            after = after[:method.start()] + replacement + after[method.end():]
    return path, after, {'status': 'already-patched' if already else 'patched',
                        'class': owner, 'methods': [signature(m[0]) for m in methods],
                        'match': 'strings + signatures + caller/callee + 60 Hz; structural no-op detection on repeat',
                        'hardcoded_obfuscated_names': False}
