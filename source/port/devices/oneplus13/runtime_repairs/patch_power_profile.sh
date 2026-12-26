#!/usr/bin/env bash
set -euo pipefail
profile_port=$1
profile_target=$2
profile_axml=$3
profile_session=$4
mkdir -p -- "$profile_session/res/xml"
# shellcheck source=/dev/null
source "$profile_port/tools/apk_patcher.sh"
toolchain_resolve_zipalign
cp -a -- "$profile_target" "$profile_session/candidate.apk"
cp -- "$profile_axml" "$profile_session/res/xml/power_profile.xml"
(cd -- "$profile_session" && zip -q -0 candidate.apk res/xml/power_profile.xml)
printf '%s\n' res/xml/power_profile.xml > "$profile_session/changed.entries"
apk_patcher_compare_contract "$profile_target" "$profile_session/candidate.apk" "$profile_session/changed.entries"
"$PORT_TOOL_ZIPALIGN" -f -P 16 4 "$profile_session/candidate.apk" "$profile_session/aligned.apk"
python3 "$profile_port/tools/apk_signing_block.py" extract "$profile_target" "$profile_session/signing.before"
python3 "$profile_port/tools/apk_signing_block.py" insert "$profile_session/aligned.apk" "$profile_session/signing.before"
cp --attributes-only --preserve=all -- "$profile_target" "$profile_session/aligned.apk"
mv -f -- "$profile_session/aligned.apk" "$profile_target"
