#!/usr/bin/env bash
set -euo pipefail
padding_port=$1
padding_target=$2
padding_source=$3
padding_session=$4
padding_record=$5
padding_paths_source=$padding_target
export PYTHONDONTWRITEBYTECODE=1
# shellcheck source=/dev/null
source "$padding_port/tools/apk_patcher.sh"
toolchain_resolve_apktool
toolchain_resolve_zipalign
"${PORT_TOOL_APKTOOL_COMMAND[@]}" d -f -s "$padding_source" -o "$padding_session/source"
"${PORT_TOOL_APKTOOL_COMMAND[@]}" d -f -s "$padding_target" -o "$padding_session/decoded"
python3 - "$padding_session" "$padding_record" <<'PY'
from pathlib import Path
import json,re,sys,xml.etree.ElementTree as ET
s,r=map(Path,sys.argv[1:])
def value(p):
    a=ET.parse(p).findall("./dimen[@name='rounded_corner_content_padding']")
    if len(a)!=1:raise RuntimeError('Named padding resource layout changed')
    return a[0].text
ref=value(s/'source/res/values/dimens.xml');p=s/'decoded/res/values/dimens.xml';old=value(p)
same=float(old.removesuffix('px'))==float(ref.removesuffix('px'))
if not same:
    text,count=re.subn(r'(<dimen name="rounded_corner_content_padding">)[^<]+(</dimen>)',lambda m:m[1]+ref+m[2],p.read_text())
    if count!=1:raise RuntimeError('Ambiguous target resource')
    p.write_text(text)
(r/'padding.json').write_text(json.dumps({'before':old,'after':ref,'changed':not same,'source':'OS3 DevicesOverlay','backup_created':False},indent=2))
(s/'changed').write_text('0' if same else '1')
PY
padding_table=$padding_target
if [[ $(<"$padding_session/changed") == 1 ]]; then
    "${PORT_TOOL_APKTOOL_COMMAND[@]}" b "$padding_session/decoded" -o "$padding_session/rebuilt.apk"
    padding_table=$padding_session/rebuilt.apk
fi
python3 "$padding_port/tools/apk_resource_paths.py" "$padding_target" "$padding_table" "$padding_paths_source" \
    "$padding_session/resources.arsc" "$padding_record/padding-resource-paths.json" "${PORT_TOOL_APKTOOL_COMMAND[2]}"
python3 - "$padding_target" "$padding_session" <<'PY'
from pathlib import Path
import sys, zipfile
target, session = map(Path, sys.argv[1:])
with zipfile.ZipFile(target) as archive:
    same = archive.read('resources.arsc') == (session / 'resources.arsc').read_bytes()
(session / 'table-changed').write_text('0' if same else '1')
PY
if [[ $(<"$padding_session/table-changed") == 0 ]]; then
    printf '%s\n' '状态栏边距及资源路径已经正确，无需重新打包。'
    exit 0
fi
cp -a -- "$padding_target" "$padding_session/candidate.apk"
(cd -- "$padding_session" && zip -q -0 candidate.apk resources.arsc)
printf '%s\n' resources.arsc > "$padding_session/changed.entries"
apk_patcher_compare_contract "$padding_target" "$padding_session/candidate.apk" "$padding_session/changed.entries"
"$PORT_TOOL_ZIPALIGN" -f -P 16 4 "$padding_session/candidate.apk" "$padding_session/aligned.apk"
python3 "$padding_port/tools/apk_signing_block.py" extract "$padding_target" "$padding_session/signing.before"
python3 "$padding_port/tools/apk_signing_block.py" insert "$padding_session/aligned.apk" "$padding_session/signing.before"
apk_patcher_compare_contract "$padding_target" "$padding_session/aligned.apk" "$padding_session/changed.entries"
cp --attributes-only --preserve=all -- "$padding_target" "$padding_session/aligned.apk"
mv -f -- "$padding_session/aligned.apk" "$padding_target"
