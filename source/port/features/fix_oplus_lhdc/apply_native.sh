#!/usr/bin/env bash
set -euo pipefail
module_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=../../tools/toolchain.sh
source "$module_dir/../../tools/toolchain.sh"
# Standalone replacement entry. The legacy apply.sh remains retired.
project="${1:?需要当前项目目录}"
record="${OP13_LHDC_RECORD_DIR:-}"
if [[ -z "$record" ]]; then
    record="$(mktemp -d "${TMPDIR:-/tmp}/op13-lhdc-record.XXXXXX")"
fi
python3 -B "$module_dir/../../devices/oneplus13/native_integration.py" \
    --project "$project" --record "$record" --lhdc-only
