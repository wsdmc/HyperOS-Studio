#!/usr/bin/env bash
set -euo pipefail
init_port_env "${1:-}"
# Both variables are initialized by the upstream module runner.
# shellcheck disable=SC2154
runtime_module="$port_dir/devices/oneplus13/runtime_repairs"
runtime_record=${OP13_RUNTIME_RECORD_DIR:-$port_dir/devices/oneplus13/records/runtime-$(date +%Y%m%d-%H%M%S)}
# project_dir is exported by init_port_env.
# shellcheck disable=SC2154
python3 "$runtime_module/runtime_repairs.py" --project "$project_dir" --record "$runtime_record"
std_print 'OnePlus 13 runtime repairs applied; no IMG or phone writes.'
