#!/usr/bin/env bash
# Selected native assets are new system additions; unknown existing files fail.
set -euo pipefail
init_port_env "${1:-}"
op13_native_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC2154 # Framework exports current project and profiles.
op13_native_record=${OP13_NATIVE_RUNTIME_RECORD:-$(mktemp -d "${TMPDIR:-/tmp}/op13-native-runtime.XXXXXX")}
op13_native_contexts=$(get_part_contexts_path system)
op13_native_fsconfig=$(get_part_fsconfig_path system)
# shellcheck disable=SC2154 # project_dir is the current framework project.
python3 -B "$op13_native_dir/preflight.py" --project "$project_dir" \
    --contexts "$op13_native_contexts" --fsconfig "$op13_native_fsconfig" \
    --record "$op13_native_record"
if [[ ! -s "$op13_native_record/payload.tsv" ]]; then
    warn_print '原版 Millet/固定 30℃：内层 system/init 缺失，已跳过，原因见 preflight.json'
else
    # Validate selected original manifests before the first project write.
    while IFS= read -r op13_native_part; do
        load_selinux_bundle_manifest "$op13_native_dir/$op13_native_part/config/selinux_bundle.tsv" "$op13_native_dir/$op13_native_part"
    done < "$op13_native_record/selected.txt"
    while IFS=$'\t' read -r op13_native_source op13_native_relative op13_native_mode; do
        [[ -n "$op13_native_relative" ]] || continue
        copy_file_missing_only "$op13_native_source" "$project_dir/$op13_native_relative"
        chmod "$op13_native_mode" -- "$project_dir/$op13_native_relative"
    done < "$op13_native_record/payload.tsv"
    merge_contexts_file "$op13_native_record/system_contexts.patch" "$op13_native_contexts"
    merge_fsconfig_file "$op13_native_record/system_fsconfig.patch" "$op13_native_fsconfig"
    while IFS= read -r op13_native_part; do
        load_selinux_bundle_manifest "$op13_native_dir/$op13_native_part/config/selinux_bundle.tsv" "$op13_native_dir/$op13_native_part"
        check_selinux_bundle_requirements "$project_dir"
        if [[ "$SELINUX_BUNDLE_ACTIVE" != true ]]; then
            err_print "原生模块 bundle 未激活：$op13_native_part"
            exit 1
        fi
    done < "$op13_native_record/selected.txt"
    std_print '已集成所选原版 Millet/固定 30℃ 模块、原始 postboot loader 和完整 CIL/genfscon'
fi
