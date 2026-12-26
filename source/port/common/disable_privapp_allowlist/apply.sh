#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
privapp_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
privapp_work=$(mktemp -d "${TMPDIR:-/tmp}/privapp-mode.XXXXXX")
trap 'rm -rf -- "$privapp_work"' EXIT
# shellcheck disable=SC2154 # project_dir is initialized by tools.sh.
PYTHONDONTWRITEBYTECODE=1 python3 "$privapp_module/prepare.py" --project "$project_dir" --output "$privapp_work"
while IFS=$'\t' read -r privapp_target privapp_key privapp_value; do
    [[ -n "$privapp_target" ]] || continue
    ensure_prop "$privapp_target" "$privapp_key" "$privapp_value"
    std_print "特权权限模式 disable：${privapp_target#"$project_dir"/}"
done < "$privapp_work/props.tsv"
