#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
# project_dir is exported by the upstream init_port_env helper.
# shellcheck disable=SC2154
rc="$project_dir/odm/etc/init/vibrator-default.rc"
check_file_exists "$rc"
python3 - "$rc" <<'PY'
from pathlib import Path
import re, sys
p = Path(sys.argv[1])
text = p.read_text(encoding='utf-8')
matches = re.findall(r'^\s*setprop\s+sys\.haptic\.motor\s+(\S+)\s*$', text, re.M)
if matches:
    # The native haptic module also sets linear before zygote in post-fs-data.
    # Multiple actions with the same value are compatible; other values are not.
    if any(value != 'linear' for value in matches):
        raise SystemExit('Existing motor assignment differs; preserve and report it')
else:
    with p.open('a', encoding='utf-8') as f:
        f.write('\n# OnePlus 13: enable linear motor without OP15 effect mappings.\n'
                'on property:sys.boot_completed=1\n    setprop sys.haptic.motor linear\n')
PY
std_print 'Only enable sys.haptic.motor=linear; preserve native vibrator HAL and effect configuration'
