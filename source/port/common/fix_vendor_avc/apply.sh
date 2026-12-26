#!/bin/bash
set -euo pipefail

patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
init_port_env "${1:-}"

std_print "统一合并 vendor SELinux 来源策略、已启用补丁片段和证据规则"
std_print "规则内容由各补丁提供；common/selinux_merge 负责 ABI、去重和最终 CIL 写回"
std_print

for part_name in vendor mi_vendor system system_ext odm; do
	check_part_exists "$part_name"
done
check_partition_metadata_tool >/dev/null

# project_dir 由 tools.sh 的 init_port_env 设置。
# shellcheck disable=SC2154
vendor_selinux="$project_dir/vendor/etc/selinux"
source_selinux="$project_dir/mi_vendor/etc/selinux"
system_selinux="$project_dir/system/system/etc/selinux"
system_ext_selinux="$project_dir/system_ext/etc/selinux"
odm_selinux="$project_dir/odm/etc/selinux"
vendor_file_contexts="$vendor_selinux/vendor_file_contexts"
vendor_property_contexts="$vendor_selinux/vendor_property_contexts"
vendor_versioned_policy="$vendor_selinux/plat_pub_versioned.cil"
vendor_service_contexts="$vendor_selinux/vendor_service_contexts"
precompiled_property_contexts="$odm_selinux/precompiled_property_contexts"
precompiled_service_contexts="$odm_selinux/precompiled_service_contexts"
vendor_metadata_contexts="$(get_part_contexts_path vendor)"
odm_metadata_contexts="$(get_part_contexts_path odm)"
odm_metadata_fsconfig="$(get_part_fsconfig_path odm)"
# shellcheck disable=SC2154 # port_dir is exported by init_port_env/tools.sh.
runtime_contexts_helper="$port_dir/tools/runtime_file_contexts.py"
check_file_exists "$runtime_contexts_helper"
precompiled_file_contexts="$(python3 -B "$runtime_contexts_helper" \
	--project "$project_dir" --partition odm --contexts "$odm_metadata_contexts" \
	--fsconfig "$odm_metadata_fsconfig" --check)"
policy_patcher="$patcher_dir/patch_vendor_avc_policy.py"
# shellcheck disable=SC2154 # port_dir is exported by init_port_env/tools.sh.
selinux_merger="$port_dir/tools/selinux_merge/selinux_merge.py"
display_service_rc="$project_dir/vendor/etc/init/vendor.xiaomi.hardware.displayfeature_aidl-service.rc"
bundle_registry="$patcher_dir/config/selinux_bundles.tsv"

for required_dir in \
	"$vendor_selinux" \
	"$source_selinux" \
	"$system_selinux" \
	"$system_ext_selinux" \
	"$odm_selinux"; do
	if [[ ! -d "$required_dir" || -L "$required_dir" ]]; then
		err_print "SELinux 目录不存在或不是普通目录：$required_dir"
		exit 1
	fi
done

for required_file in \
	"$vendor_selinux/vendor_sepolicy.cil" \
	"$source_selinux/vendor_sepolicy.cil" \
	"$vendor_selinux/plat_sepolicy_vers.txt" \
	"$source_selinux/plat_sepolicy_vers.txt" \
	"$source_selinux/genfs_labels_version.txt" \
	"$vendor_selinux/plat_pub_versioned.cil" \
	"$system_selinux/plat_sepolicy.cil" \
	"$system_ext_selinux/system_ext_sepolicy.cil" \
	"$vendor_file_contexts" \
	"$vendor_property_contexts" \
	"$precompiled_property_contexts" \
	"$vendor_metadata_contexts" \
	"$odm_metadata_contexts" \
	"$odm_metadata_fsconfig" \
	"$policy_patcher" \
	"$selinux_merger"; do
	check_file_exists "$required_file"
	if [[ -L "$required_file" ]]; then
		err_print "SELinux 修补输入不能是符号链接：$required_file"
		exit 1
	fi
done

api_version="$(tr -d '[:space:]' < "$vendor_selinux/plat_sepolicy_vers.txt")"
if [[ ! "$api_version" =~ ^[0-9]+$ ]]; then
	err_print "plat_sepolicy_vers.txt 不是单一数字 API 版本：$api_version"
	exit 1
fi

policy_targets=("$vendor_selinux/vendor_sepolicy.cil")
if [[ -e "$vendor_selinux/vendor_sepolicy_debug.cil" || -L "$vendor_selinux/vendor_sepolicy_debug.cil" ]]; then
	if [[ ! -f "$vendor_selinux/vendor_sepolicy_debug.cil" || -L "$vendor_selinux/vendor_sepolicy_debug.cil" ]]; then
		err_print "vendor_sepolicy_debug.cil 不是普通文件：$vendor_selinux/vendor_sepolicy_debug.cil"
		exit 1
	fi
	policy_targets+=("$vendor_selinux/vendor_sepolicy_debug.cil")
fi

python3 -B "$runtime_contexts_helper" \
	--project "$project_dir" --partition odm --contexts "$odm_metadata_contexts" \
	--fsconfig "$odm_metadata_fsconfig" --apply >/dev/null

temporary_files=()
temporary_dirs=()
cleanup() {
	local temporary_file
	local temporary_dir
	for temporary_file in "${temporary_files[@]}"; do
		rm -f -- "$temporary_file"
	done
	for temporary_dir in "${temporary_dirs[@]}"; do
		rm -rf -- "$temporary_dir"
	done
}
trap cleanup EXIT

vendor_merge_dir="$(mktemp -d "$(get_config_path '.fix_vendor_avc_merge.XXXXXX')")"
temporary_dirs+=("$vendor_merge_dir")
vendor_reconcile_dir="$(mktemp -d "$(get_config_path '.fix_vendor_avc_reconcile.XXXXXX')")"
temporary_dirs+=("$vendor_reconcile_dir")
cp -a -- "$vendor_selinux/." "$vendor_reconcile_dir/"
if [[ -n "${OP13_RUNTIME_RECORD_DIR:-}" ]]; then
    mkdir -p -- "$OP13_RUNTIME_RECORD_DIR"
    reconcile_report="$OP13_RUNTIME_RECORD_DIR/selinux-context-reconciliation.json"
else
    reconcile_report="$(get_config_path 'selinux-context-reconciliation.json')"
fi
reconcile_args=(
    --contexts "$vendor_file_contexts"
    --output "$vendor_reconcile_dir/vendor_file_contexts"
    --project "$project_dir"
    --metadata "$vendor_metadata_contexts"
    --metadata "$odm_metadata_contexts"
    --report "$reconcile_report"
)
if [[ -n "${SELINUX_CONTEXT_BASE_ROOT:-}" ]]; then
    reconcile_args+=(--base-root "$SELINUX_CONTEXT_BASE_ROOT")
fi
python3 "$patcher_dir/reconcile_file_contexts.py" "${reconcile_args[@]}"
python3 "$selinux_merger" merge-vendor \
    --target-dir "$vendor_reconcile_dir" \
    --source-dir "$source_selinux" \
    --output-dir "$vendor_merge_dir" \
    --contexts-only

merged_or_target() {
	local filename="${1:-}"
	local merged_file="$vendor_merge_dir/$filename"
	local target_file="$vendor_selinux/$filename"
	if [[ -e "$merged_file" || -L "$merged_file" ]]; then
		if [[ ! -f "$merged_file" || -L "$merged_file" ]]; then
			err_print "vendor SELinux 合并输出无效：$merged_file"
			return 1
		fi
		printf '%s\n' "$merged_file"
	else
		printf '%s\n' "$target_file"
	fi
}

effective_vendor_policy="$(merged_or_target vendor_sepolicy.cil)"
effective_vendor_file_contexts="$(merged_or_target vendor_file_contexts)"
effective_vendor_property_contexts="$(merged_or_target vendor_property_contexts)"
effective_vendor_service_contexts=""

validate_context_fragment() {
	local fragment_file="${1:-}"
	local policy_file="${2:-}"
	local target_name="${3:-}"
	local context_key
	local context_value
	local extra_field
	local normalized_context_key
	local context_type
	local entry_count=0
	declare -A seen_keys=()

	case "$target_name" in
		vendor_property_contexts|precompiled_property_contexts)
			python3 "$policy_patcher" validate-property-contexts \
				--fragment "$fragment_file" --policy "$policy_file" \
				--policy "$vendor_versioned_policy" --policy "$system_selinux/plat_sepolicy.cil" \
				--policy "$system_ext_selinux/system_ext_sepolicy.cil"
			return $?
			;;
	esac

	check_file_exists "$fragment_file" || return 1
	check_file_exists "$policy_file" || return 1
	if [[ -L "$fragment_file" ]]; then
		err_print "SELinux context 片段不能是符号链接：$fragment_file"
		return 1
	fi
	while IFS=$' \t' read -r context_key context_value extra_field || \
		[[ -n "$context_key" || -n "$context_value" ]]; do
		context_key="${context_key%$'\r'}"
		context_value="${context_value%$'\r'}"
		extra_field="${extra_field%$'\r'}"
		[[ -z "$context_key" || "$context_key" == \#* ]] && continue
		if [[ -z "$context_value" || -n "$extra_field" || \
			! "$context_value" =~ ^u:object_r:([A-Za-z0-9_]+):s0$ ]]; then
			err_print "SELinux context 片段格式错误：$fragment_file"
			return 1
		fi
		normalized_context_key="${context_key//\\/}"
		if [[ -n "${seen_keys[$normalized_context_key]+present}" ]]; then
			err_print "SELinux context 片段键重复：$context_key（$fragment_file）"
			return 1
		fi
		seen_keys["$normalized_context_key"]=1
		context_type="${BASH_REMATCH[1]}"
		if ! grep -Fqx "(type $context_type)" "$policy_file" &&
			! grep -Fqx "(type $context_type)" "$vendor_versioned_policy" &&
			! grep -Fqx "(type $context_type)" "$system_selinux/plat_sepolicy.cil"; then
			err_print "生成的 vendor policy 缺少 context 类型：$context_type"
			return 1
		fi
		entry_count=$((entry_count + 1))
	done < "$fragment_file"
	if (( entry_count == 0 )); then
		err_print "SELinux context 片段没有有效条目：$fragment_file"
		return 1
	fi
}

verify_context_fragment_applied() {
	local fragment_file="${1:-}"
	local target_file="${2:-}"
	local target_name="${3:-}"
	local context_key
	local context_value
	local extra_field

	case "$target_name" in
		vendor_property_contexts|precompiled_property_contexts)
			python3 "$policy_patcher" verify-property-contexts \
				--fragment "$fragment_file" --contexts "$target_file"
			return $?
			;;
	esac

	check_file_exists "$fragment_file" || return 1
	check_file_exists "$target_file" || return 1
	while IFS=$' \t' read -r context_key context_value extra_field || \
		[[ -n "$context_key" || -n "$context_value" ]]; do
		context_key="${context_key%$'\r'}"
		context_value="${context_value%$'\r'}"
		extra_field="${extra_field%$'\r'}"
		[[ -z "$context_key" || "$context_key" == \#* ]] && continue
		if ! awk \
			-v expected_key="$context_key" \
			-v expected_context="$context_value" \
			'
				BEGIN {
					gsub(/\\/, "", expected_key)
				}
				/^[[:space:]]*($|#)/ {
					next
				}
				{
					actual_key = $1
					gsub(/\\/, "", actual_key)
					if (actual_key == expected_key) {
						key_count++
						if (NF == 2 && $2 == expected_context) {
							exact_count++
						}
					}
				}
				END {
					exit !(key_count == 1 && exact_count == 1)
				}
			' "$target_file"; then
			err_print "SELinux context 未唯一应用或标签不一致：$context_key（$target_file）"
			return 1
		fi
	done < "$fragment_file"
}

merge_bundle_contexts_file() {
	local fragment_file="${1:-}"
	local generated_file="${2:-}"
	local target_name="${3:-}"
	local merged_file

	case "$target_name" in
		vendor_property_contexts|precompiled_property_contexts)
			merged_file="$(mktemp "$(get_config_path '.fix_vendor_avc_property_merge.XXXXXX')")"
			temporary_files+=("$merged_file")
			python3 "$policy_patcher" merge-property-contexts \
				--contexts "$generated_file" --fragment "$fragment_file" --output "$merged_file"
			_install_generated_file "$merged_file" "$generated_file"
			;;
		*) merge_contexts_file "$fragment_file" "$generated_file" ;;
	esac
}

verify_context_merge_idempotent() {
	local fragment_file="${1:-}"
	local generated_file="${2:-}"
	local target_name="${3:-}"
	local verification_file

	verification_file="$(mktemp "$(get_config_path '.fix_vendor_avc_context_verify.XXXXXX')")"
	temporary_files+=("$verification_file")
	cp -p -- "$generated_file" "$verification_file"
	merge_bundle_contexts_file "$fragment_file" "$verification_file" "$target_name"
	if ! cmp -s -- "$generated_file" "$verification_file"; then
		err_print "SELinux context 合并不是幂等结果：$fragment_file -> $generated_file"
		return 1
	fi
}

check_file_exists "$bundle_registry"
if [[ -L "$bundle_registry" ]]; then
	err_print "SELinux bundle registry 不能是符号链接：$bundle_registry"
	exit 1
fi

bundle_policy_fragments=()
bundle_context_targets=()
bundle_context_fragments=()
bundle_context_owners=()
enabled_bundle_names=()
declare -A seen_bundle_names=()
# shellcheck disable=SC2154 # port_dir is exported by init_port_env/tools.sh.
port_dir_real="$(cd -- "$port_dir" && pwd -P)"
while IFS=$'\t' read -r bundle_name bundle_relative_dir bundle_relative_manifest bundle_extra || \
	[[ -n "$bundle_name" || -n "$bundle_relative_dir" || -n "$bundle_relative_manifest" ]]; do
	bundle_name="${bundle_name%$'\r'}"
	bundle_relative_dir="${bundle_relative_dir%$'\r'}"
	bundle_relative_manifest="${bundle_relative_manifest%$'\r'}"
	bundle_extra="${bundle_extra%$'\r'}"
	[[ -z "$bundle_name" || "$bundle_name" == \#* ]] && continue
	if [[ -z "$bundle_relative_dir" || -z "$bundle_relative_manifest" || -n "$bundle_extra" || \
		! "$bundle_name" =~ ^[A-Za-z0-9_]+$ || \
		! "$bundle_relative_dir" =~ ^[A-Za-z0-9_./-]+$ || \
		! "$bundle_relative_manifest" =~ ^[A-Za-z0-9_./-]+$ ]] || \
		! _is_safe_relative_path "$bundle_relative_dir" || \
		! _is_safe_relative_path "$bundle_relative_manifest"; then
		err_print "SELinux bundle registry 格式或相对路径错误：$bundle_registry"
		exit 1
	fi
	if [[ -n "${seen_bundle_names[$bundle_name]+present}" ]]; then
		err_print "SELinux bundle registry 名称重复：$bundle_name"
		exit 1
	fi
	seen_bundle_names["$bundle_name"]=1
	bundle_dir="$port_dir_real/$bundle_relative_dir"
	manifest_file="$bundle_dir/$bundle_relative_manifest"
	if [[ ! -d "$bundle_dir" || -L "$bundle_dir" || ! -f "$manifest_file" || -L "$manifest_file" ]]; then
		err_print "SELinux bundle registry 指向无效目录或清单：$bundle_name"
		exit 1
	fi
	bundle_dir_real="$(cd -- "$bundle_dir" && pwd -P)"
	case "$bundle_dir_real" in
		"$port_dir_real"/*) ;;
		*)
			err_print "SELinux bundle registry 目录越出 port：$bundle_name"
			exit 1
			;;
	esac
	manifest_real="$(realpath -e -- "$manifest_file")"
	case "$manifest_real" in
		"$bundle_dir_real"/*) ;;
		*)
			err_print "SELinux bundle registry 清单越出 bundle 目录：$bundle_name"
			exit 1
			;;
	esac
	load_selinux_bundle_manifest "$manifest_real" "$bundle_dir_real"
	check_selinux_bundle_requirements "$project_dir"
	if [[ "$SELINUX_BUNDLE_ACTIVE" != true ]]; then
		continue
	fi
	for policy_generator in "${SELINUX_BUNDLE_POLICY_GENERATORS[@]}"; do
		generated_fragment="$(mktemp "$(get_config_path '.selinux_provider.XXXXXX')")"
		temporary_files+=("$generated_fragment")
		python3 "$policy_generator" --project "$project_dir" --output "$generated_fragment"
		if [[ ! -s "$generated_fragment" || -L "$generated_fragment" ]]; then
			err_print "SELinux provider 未生成有效片段：$bundle_name"
			exit 1
		fi
		SELINUX_BUNDLE_POLICY_FRAGMENTS+=("$generated_fragment")
	done
	enabled_bundle_names+=("$bundle_name")
	bundle_policy_fragments+=("${SELINUX_BUNDLE_POLICY_FRAGMENTS[@]}")
	for bundle_context_index in "${!SELINUX_BUNDLE_CONTEXT_FRAGMENTS[@]}"; do
		bundle_context_targets+=("${SELINUX_BUNDLE_CONTEXT_TARGETS[$bundle_context_index]}")
		bundle_context_fragments+=("${SELINUX_BUNDLE_CONTEXT_FRAGMENTS[$bundle_context_index]}")
		bundle_context_owners+=("$bundle_name")
	done
done < "$bundle_registry"

bundle_context_manifest="$(mktemp "$(get_config_path '.fix_vendor_avc_context_manifest.XXXXXX')")"
temporary_files+=("$bundle_context_manifest")
: > "$bundle_context_manifest"
if (( ${#bundle_context_targets[@]} != ${#bundle_context_fragments[@]} )) || \
	(( ${#bundle_context_targets[@]} != ${#bundle_context_owners[@]} )); then
	err_print "SELinux bundle contexts 注册结果长度不一致"
	exit 1
fi
for bundle_context_index in "${!bundle_context_fragments[@]}"; do
	bundle_frag_path="${bundle_context_fragments[$bundle_context_index]}"
	if [[ "${_port_is_msys_win:-false}" == true && "$bundle_frag_path" == /* ]]; then
		bundle_frag_path="$(cygpath -m -- "$bundle_frag_path")"
	fi
	printf '%s\t%s\t%s\n' \
		"${bundle_context_owners[$bundle_context_index]}" \
		"${bundle_context_targets[$bundle_context_index]}" \
		"$bundle_frag_path" >> "$bundle_context_manifest"
done
python3 "$selinux_merger" batch-context-bundles \
	--mode check-ownership \
	--manifest "$bundle_context_manifest"

vendor_service_contexts_enabled=false
precompiled_service_contexts_enabled=false
for bundle_context_target in "${bundle_context_targets[@]}"; do
	case "$bundle_context_target" in
		vendor_file_contexts|precompiled_file_contexts|odm_metadata_contexts|vendor_property_contexts|precompiled_property_contexts)
			;;
		vendor_service_contexts)
			vendor_service_contexts_enabled=true
			;;
		precompiled_service_contexts)
			precompiled_service_contexts_enabled=true
			;;
		*)
			err_print "SELinux bundle 使用了不受支持的 contexts 目标：$bundle_context_target"
			exit 1
			;;
	esac
done
if [[ "$vendor_service_contexts_enabled" == true ]]; then
	check_file_exists "$vendor_service_contexts"
	if [[ -L "$vendor_service_contexts" ]]; then
		err_print "SELinux 修补输入不能是符号链接：$vendor_service_contexts"
		exit 1
	fi
	effective_vendor_service_contexts="$(merged_or_target vendor_service_contexts)"
fi
if [[ "$precompiled_service_contexts_enabled" == true ]]; then
	check_file_exists "$precompiled_service_contexts"
	if [[ -L "$precompiled_service_contexts" ]]; then
		err_print "SELinux 修补输入不能是符号链接：$precompiled_service_contexts"
		exit 1
	fi
fi

temporary_avc_fragment="$(mktemp "$(get_config_path '.fix_vendor_avc_policy_fragment.XXXXXX')")"
temporary_files+=("$temporary_avc_fragment")
# Migrate complete old ABI rule shapes only when their provider is active.
# Normal/debug source views remain temporary until all bundle checks pass.
if [[ " ${enabled_bundle_names[*]} " == *" fix_oplus_avc "* ]]; then
    oplus_abi_migrator="$port_dir/common/fix_oplus_avc/migrate_policy.py"
    check_file_exists "$oplus_abi_migrator"
    if [[ -n "${OP13_RUNTIME_RECORD_DIR:-}" ]]; then
        mkdir -p -- "$OP13_RUNTIME_RECORD_DIR"
        oplus_abi_report_dir="$OP13_RUNTIME_RECORD_DIR"
    else
        oplus_abi_report_dir="$(get_config_dir)"
    fi
    oplus_abi_pids=()
    for oplus_abi_policy in "${policy_targets[@]}"; do
        oplus_abi_name="$(basename -- "$oplus_abi_policy")"
        oplus_abi_candidate="$vendor_reconcile_dir/$oplus_abi_name"
        oplus_abi_input="$oplus_abi_candidate"
        if [[ "$oplus_abi_policy" == "${policy_targets[0]}" ]]; then
            oplus_abi_input="$effective_vendor_policy"
        fi
        python3 -B "$oplus_abi_migrator" \
            --policy "$oplus_abi_input" --output "$oplus_abi_candidate" \
            --versioned-policy "$vendor_versioned_policy" --api-version "$api_version" \
            --report "$oplus_abi_report_dir/oplus-avc-abi-$oplus_abi_name.json" &
        oplus_abi_pids+=($!)
    done
    oplus_abi_rc=0
    for oplus_abi_pid in "${oplus_abi_pids[@]}"; do
        if ! wait "$oplus_abi_pid"; then
            oplus_abi_rc=$?
        fi
    done
    if (( oplus_abi_rc != 0 )); then
        exit "$oplus_abi_rc"
    fi
    effective_vendor_policy="$vendor_reconcile_dir/vendor_sepolicy.cil"
fi
common_patcher_args=(
	--platform-policy "$system_selinux/plat_sepolicy.cil"
	--versioned-policy "$vendor_selinux/plat_pub_versioned.cil"
	--system-ext-policy "$system_ext_selinux/system_ext_sepolicy.cil"
	--api-version "$api_version"
)
python3 "$policy_patcher" \
	--policy "$effective_vendor_policy" \
	"${common_patcher_args[@]}" \
	--fragment-output "$temporary_avc_fragment"

policy_fragments=("$temporary_avc_fragment")
policy_fragments+=("${bundle_policy_fragments[@]}")
display_enabled=false
if [[ -e "$display_service_rc" || -L "$display_service_rc" ]]; then
	if [[ ! -f "$display_service_rc" || -L "$display_service_rc" ]]; then
		err_print "DisplayFeature 服务 rc 不是普通文件：$display_service_rc"
		exit 1
	fi
	if ! grep -Fqx \
		'    interface aidl vendor.xiaomi.hardware.displayfeature_aidl.IDisplayFeature/default' \
		"$display_service_rc"; then
		err_print "DisplayFeature 服务 rc 缺少 AIDL interface，拒绝套用其 SELinux 片段"
		exit 1
	fi
	if [[ ! " ${enabled_bundle_names[*]} " =~ [[:space:]]oplus_displayfeature_bridge[[:space:]] ]]; then
		err_print "DisplayFeature 服务已安装，但 SELinux bundle 未启用"
		exit 1
	fi
	display_enabled=true
fi

guard_fragment_args=(
	guard-policy-fragments
	--api-version "$api_version"
	--policy "$effective_vendor_policy"
	--policy "$vendor_versioned_policy"
	--policy "$system_selinux/plat_sepolicy.cil"
	--policy "$system_ext_selinux/system_ext_sepolicy.cil"
)
for optional_split_policy in \
	"$project_dir/product/etc/selinux/product_sepolicy.cil" \
	"$odm_selinux/odm_sepolicy.cil"; do
	if [[ -e "$optional_split_policy" || -L "$optional_split_policy" ]]; then
		if [[ ! -f "$optional_split_policy" || -L "$optional_split_policy" ]]; then
			err_print "可选 split SELinux policy 不是普通文件：$optional_split_policy"
			exit 1
		fi
		guard_fragment_args+=(--policy "$optional_split_policy")
	fi
done
guarded_policy_fragments=()
for fragment_index in "${!policy_fragments[@]}"; do
	guarded_fragment="$(mktemp "$(get_config_path ".fix_vendor_avc_guarded_frag_${fragment_index}.XXXXXX")")"
	temporary_files+=("$guarded_fragment")
	guarded_policy_fragments+=("$guarded_fragment")
	guard_fragment_args+=(--fragment-pair "${policy_fragments[$fragment_index]}" "$guarded_fragment")
done
python3 "$policy_patcher" "${guard_fragment_args[@]}"
policy_fragments=("${guarded_policy_fragments[@]}")

temporary_policy_files=()
policy_merge_pids=()
policy_merge_logs=()
for policy_index in "${!policy_targets[@]}"; do
	policy_input="$vendor_reconcile_dir/$(basename -- "${policy_targets[$policy_index]}")"
	if (( policy_index == 0 )); then
		policy_input="$effective_vendor_policy"
	fi
	temporary_policy="$(mktemp "$(get_config_path ".fix_vendor_avc_policy_${policy_index}.XXXXXX")")"
	temporary_log="$(mktemp "$(get_config_path ".fix_vendor_avc_policy_log_${policy_index}.XXXXXX")")"
	temporary_files+=("$temporary_policy" "$temporary_log")
	temporary_policy_files+=("$temporary_policy")
	policy_merge_logs+=("$temporary_log")
	merge_policy_args=(
		merge-policy
		--policy "$policy_input"
		--output "$temporary_policy"
		--api-version "$api_version"
		--replace-marker common/fix_vendor_avc
	)
	for policy_fragment in "${policy_fragments[@]}"; do
		merge_policy_args+=(--fragment "$policy_fragment")
	done
	python3 "$selinux_merger" "${merge_policy_args[@]}" > "$temporary_log" &
	policy_merge_pids+=($!)
done
policy_merge_rc=0
for policy_index in "${!policy_merge_pids[@]}"; do
	if ! wait "${policy_merge_pids[$policy_index]}"; then
		policy_merge_rc=$?
	fi
done
if (( policy_merge_rc != 0 )); then
	for policy_index in "${!policy_merge_logs[@]}"; do
		cat -- "${policy_merge_logs[$policy_index]}" >&2 || true
	done
	exit "$policy_merge_rc"
fi
for policy_index in "${!policy_merge_pids[@]}"; do
	cat -- "${policy_merge_logs[$policy_index]}"
	chmod --reference="${policy_targets[$policy_index]}" -- "${temporary_policy_files[$policy_index]}"
done
temporary_vendor_file_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_vendor_file_contexts.XXXXXX')")"
temporary_vendor_property_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_vendor_property_contexts.XXXXXX')")"
temporary_precompiled_file_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_precompiled_file_contexts.XXXXXX')")"
temporary_precompiled_property_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_precompiled_property_contexts.XXXXXX')")"
temporary_vendor_metadata_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_vendor_metadata_contexts.XXXXXX')")"
temporary_odm_metadata_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_odm_metadata_contexts.XXXXXX')")"
temporary_odm_metadata_fsconfig="$(mktemp "$(get_config_path '.fix_vendor_avc_odm_metadata_fsconfig.XXXXXX')")"
temporary_files+=(
	"$temporary_vendor_file_contexts"
	"$temporary_vendor_property_contexts"
	"$temporary_precompiled_file_contexts"
	"$temporary_precompiled_property_contexts"
	"$temporary_vendor_metadata_contexts"
	"$temporary_odm_metadata_contexts"
	"$temporary_odm_metadata_fsconfig"
)
temporary_vendor_service_contexts=""
temporary_precompiled_service_contexts=""
if [[ "$vendor_service_contexts_enabled" == true ]]; then
	temporary_vendor_service_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_vendor_service_contexts.XXXXXX')")"
	temporary_files+=("$temporary_vendor_service_contexts")
fi
if [[ "$precompiled_service_contexts_enabled" == true ]]; then
	temporary_precompiled_service_contexts="$(mktemp "$(get_config_path '.fix_vendor_avc_precompiled_service_contexts.XXXXXX')")"
	temporary_files+=("$temporary_precompiled_service_contexts")
fi

# Context/property patching must validate against the fully merged temporary
# policy.  ``effective_vendor_policy`` is only the pre-patch source merge and
# still contains the old unified block when this module is rerun.
ctx_patch_pids=()
python3 "$policy_patcher" \
	--policy "${temporary_policy_files[0]}" \
	"${common_patcher_args[@]}" \
	--contexts "$effective_vendor_file_contexts" \
	--contexts-output "$temporary_vendor_file_contexts" \
	--property-contexts "$effective_vendor_property_contexts" \
	--property-contexts-output "$temporary_vendor_property_contexts" &
ctx_patch_pids+=($!)
python3 "$policy_patcher" \
	--policy "${temporary_policy_files[0]}" \
	"${common_patcher_args[@]}" \
	--contexts "$precompiled_file_contexts" \
	--contexts-output "$temporary_precompiled_file_contexts" \
	--property-contexts "$precompiled_property_contexts" \
	--property-contexts-output "$temporary_precompiled_property_contexts" &
ctx_patch_pids+=($!)
python3 "$policy_patcher" \
	--policy "${temporary_policy_files[0]}" \
	"${common_patcher_args[@]}" \
	--contexts "$vendor_metadata_contexts" \
	--contexts-output "$temporary_vendor_metadata_contexts" \
	--qguard-only &
ctx_patch_pids+=($!)
if [[ "$vendor_service_contexts_enabled" == true ]]; then
	cp -p -- "$effective_vendor_service_contexts" "$temporary_vendor_service_contexts"
fi
if [[ "$precompiled_service_contexts_enabled" == true ]]; then
	cp -p -- "$precompiled_service_contexts" "$temporary_precompiled_service_contexts"
fi
ctx_patch_rc=0
for ctx_patch_pid in "${ctx_patch_pids[@]}"; do
	if ! wait "$ctx_patch_pid"; then
		ctx_patch_rc=$?
	fi
done
if (( ctx_patch_rc != 0 )); then
	exit "$ctx_patch_rc"
fi

# ODM precompiled contexts are loaded early. Removing stale compiled policy
# files forces init to rebuild the split policy with the unified CIL block.
cp -p -- "$odm_metadata_contexts" "$temporary_odm_metadata_contexts"
cp -p -- "$odm_metadata_fsconfig" "$temporary_odm_metadata_fsconfig"

generated_context_target() {
	case "${1:-}" in
		vendor_file_contexts) printf '%s\n' "$temporary_vendor_file_contexts" ;;
		precompiled_file_contexts) printf '%s\n' "$temporary_precompiled_file_contexts" ;;
		odm_metadata_contexts) printf '%s\n' "$temporary_odm_metadata_contexts" ;;
		vendor_property_contexts) printf '%s\n' "$temporary_vendor_property_contexts" ;;
		precompiled_property_contexts) printf '%s\n' "$temporary_precompiled_property_contexts" ;;
		vendor_service_contexts) printf '%s\n' "$temporary_vendor_service_contexts" ;;
		precompiled_service_contexts) printf '%s\n' "$temporary_precompiled_service_contexts" ;;
		*)
			err_print "不受支持的 SELinux bundle contexts 目标：${1:-}"
			return 1
			;;
	esac
}

installed_context_target() {
	case "${1:-}" in
		vendor_file_contexts) printf '%s\n' "$vendor_file_contexts" ;;
		precompiled_file_contexts) printf '%s\n' "$precompiled_file_contexts" ;;
		odm_metadata_contexts) printf '%s\n' "$odm_metadata_contexts" ;;
		vendor_property_contexts) printf '%s\n' "$vendor_property_contexts" ;;
		precompiled_property_contexts) printf '%s\n' "$precompiled_property_contexts" ;;
		vendor_service_contexts) printf '%s\n' "$vendor_service_contexts" ;;
		precompiled_service_contexts) printf '%s\n' "$precompiled_service_contexts" ;;
		*)
			err_print "不受支持的 SELinux bundle contexts 目标：${1:-}"
			return 1
			;;
	esac
}

normalize_generated_contexts() {
	local logical_filename="${1:-}"
	local generated_file="${2:-}"
	local normalized_file

	normalized_file="$(mktemp "$(get_config_path '.fix_vendor_avc_context_normalized.XXXXXX')")"
	temporary_files+=("$normalized_file")
	python3 "$selinux_merger" normalize-contexts \
		--contexts "$generated_file" \
		--output "$normalized_file" \
		--filename "$logical_filename"
	_install_generated_file "$normalized_file" "$generated_file"
}

precompiled_policy_names=(
	precompiled_sepolicy
	precompiled_sepolicy.plat_and_mapping.sha256
	precompiled_sepolicy.plat_sepolicy_and_mapping.sha256
	precompiled_sepolicy.product_sepolicy_and_mapping.sha256
	precompiled_sepolicy.system_ext_sepolicy_and_mapping.sha256
	precompiled_sepolicy_debug
	precompiled_sepolicy_debug.plat_sepolicy_and_mapping.sha256
	precompiled_sepolicy_debug.product_sepolicy_and_mapping.sha256
	precompiled_sepolicy_debug.system_ext_sepolicy_and_mapping.sha256
)
batch_context_args=(
	batch-context-bundles
	--mode apply
	--manifest "$bundle_context_manifest"
	--metadata-tool "$(check_partition_metadata_tool)"
	--core-policy "${temporary_policy_files[0]}"
	--core-policy "$vendor_versioned_policy"
	--core-policy "$system_selinux/plat_sepolicy.cil"
	--extra-property-policy "$system_ext_selinux/system_ext_sepolicy.cil"
	--target vendor_file_contexts "$temporary_vendor_file_contexts"
	--target precompiled_file_contexts "$temporary_precompiled_file_contexts"
	--target odm_metadata_contexts "$temporary_odm_metadata_contexts"
	--target vendor_property_contexts "$temporary_vendor_property_contexts"
	--target precompiled_property_contexts "$temporary_precompiled_property_contexts"
	--normalize vendor_file_contexts vendor_file_contexts
	--normalize vendor_property_contexts vendor_property_contexts
)
if [[ "$vendor_service_contexts_enabled" == true ]]; then
	batch_context_args+=(
		--target vendor_service_contexts "$temporary_vendor_service_contexts"
		--normalize vendor_service_contexts vendor_service_contexts
	)
fi
if [[ "$precompiled_service_contexts_enabled" == true ]]; then
	batch_context_args+=(
		--target precompiled_service_contexts "$temporary_precompiled_service_contexts"
	)
fi
for precompiled_policy_name in "${precompiled_policy_names[@]}"; do
	batch_context_args+=(
		--remove-metadata-prefix contexts "$temporary_odm_metadata_contexts" "/odm/etc/selinux/$precompiled_policy_name"
		--remove-metadata-prefix fsconfig "$temporary_odm_metadata_fsconfig" "odm/etc/selinux/$precompiled_policy_name"
	)
done
python3 "$selinux_merger" "${batch_context_args[@]}"
for generated_metadata in "$temporary_odm_metadata_contexts" "$temporary_odm_metadata_fsconfig"; do
	if grep -Fq 'precompiled_sepolicy' "$generated_metadata"; then
		err_print "预编译策略 metadata 清理不完整：$generated_metadata"
		exit 1
	fi
done

# Optional repeat-merge idempotency re-run when explicitly requested.
if [[ "${OP13_VERIFY_SELINUX_IDEMPOTENCY:-0}" == "1" ]]; then
	for policy_index in "${!policy_targets[@]}"; do
		policy_target="${policy_targets[$policy_index]}"
		verify_policy="$(mktemp "$(get_config_path '.fix_vendor_avc_verify_policy.XXXXXX')")"
		temporary_files+=("$verify_policy")
		verify_args=(
			merge-policy
			--policy "${temporary_policy_files[$policy_index]}"
			--output "$verify_policy"
			--api-version "$api_version"
			--replace-marker common/fix_vendor_avc
		)
		for policy_fragment in "${policy_fragments[@]}"; do
			verify_args+=(--fragment "$policy_fragment")
		done
		python3 "$selinux_merger" "${verify_args[@]}" >/dev/null
		if ! cmp -s -- "$verify_policy" "${temporary_policy_files[$policy_index]}"; then
			err_print "统一 SELinux policy 合并不是幂等结果：$policy_target"
			exit 1
		fi
	done
fi

# Verify both property outputs before any generated policy/context is installed.
prop_check_pids=()
for generated_property_contexts in \
	"$temporary_vendor_property_contexts" "$temporary_precompiled_property_contexts"; do
	python3 "$policy_patcher" \
		--policy "${temporary_policy_files[0]}" \
		"${common_patcher_args[@]}" \
		--property-contexts "$generated_property_contexts" \
		--check &
	prop_check_pids+=($!)
done
prop_check_rc=0
for prop_check_pid in "${prop_check_pids[@]}"; do
	if ! wait "$prop_check_pid"; then
		prop_check_rc=$?
	fi
done
if (( prop_check_rc != 0 )); then
	exit "$prop_check_rc"
fi

# Install source-vendor merge outputs first; patched policy/context outputs below
# deliberately supersede the corresponding files.
while IFS= read -r -d '' generated_file; do
	if [[ ! -f "$generated_file" || -L "$generated_file" ]]; then
		err_print "SELinux 合并生成了无效文件：$generated_file"
		exit 1
	fi
	_install_generated_file "$generated_file" "$vendor_selinux/$(basename -- "$generated_file")"
done < <(find "$vendor_merge_dir" -maxdepth 1 -type f -print0)
for policy_index in "${!policy_targets[@]}"; do
	_install_generated_file "${temporary_policy_files[$policy_index]}" "${policy_targets[$policy_index]}"
done
_install_generated_file "$temporary_vendor_file_contexts" "$vendor_file_contexts"
_install_generated_file "$temporary_vendor_property_contexts" "$vendor_property_contexts"
_install_generated_file "$temporary_precompiled_file_contexts" "$precompiled_file_contexts"
_install_generated_file "$temporary_precompiled_property_contexts" "$precompiled_property_contexts"
if [[ "$vendor_service_contexts_enabled" == true ]]; then
	_install_generated_file "$temporary_vendor_service_contexts" "$vendor_service_contexts"
fi
if [[ "$precompiled_service_contexts_enabled" == true ]]; then
	_install_generated_file "$temporary_precompiled_service_contexts" "$precompiled_service_contexts"
fi
_install_generated_file "$temporary_vendor_metadata_contexts" "$vendor_metadata_contexts"
_install_generated_file "$temporary_odm_metadata_contexts" "$odm_metadata_contexts"
_install_generated_file "$temporary_odm_metadata_fsconfig" "$odm_metadata_fsconfig"

for precompiled_policy_name in "${precompiled_policy_names[@]}"; do
	remove_path_if_exists "$odm_selinux/$precompiled_policy_name"
done

post_check_pids=()
for policy_index in "${!policy_targets[@]}"; do
	if (( policy_index > 0 )); then
		python3 "$policy_patcher" \
			--policy "${policy_targets[$policy_index]}" \
			"${common_patcher_args[@]}" \
			--check &
		post_check_pids+=($!)
	fi
done
python3 "$policy_patcher" \
	--policy "${policy_targets[0]}" \
	"${common_patcher_args[@]}" \
	--contexts "$vendor_file_contexts" \
	--property-contexts "$vendor_property_contexts" \
	--check &
post_check_pids+=($!)
python3 "$policy_patcher" \
	--policy "${policy_targets[0]}" \
	"${common_patcher_args[@]}" \
	--contexts "$precompiled_file_contexts" \
	--property-contexts "$precompiled_property_contexts" \
	--check &
post_check_pids+=($!)
python3 "$policy_patcher" \
	--policy "${policy_targets[0]}" \
	"${common_patcher_args[@]}" \
	--contexts "${vendor_metadata_contexts}" \
	--qguard-only \
	--check &
post_check_pids+=($!)
verify_installed_args=(
	batch-context-bundles
	--mode verify-only
	--manifest "$bundle_context_manifest"
	--target vendor_file_contexts "$vendor_file_contexts"
	--target precompiled_file_contexts "$precompiled_file_contexts"
	--target odm_metadata_contexts "$odm_metadata_contexts"
	--target vendor_property_contexts "$vendor_property_contexts"
	--target precompiled_property_contexts "$precompiled_property_contexts"
)
if [[ "$vendor_service_contexts_enabled" == true ]]; then
	verify_installed_args+=(--target vendor_service_contexts "$vendor_service_contexts")
fi
if [[ "$precompiled_service_contexts_enabled" == true ]]; then
	verify_installed_args+=(--target precompiled_service_contexts "$precompiled_service_contexts")
fi
python3 "$selinux_merger" "${verify_installed_args[@]}" &
post_check_pids+=($!)
post_check_rc=0
for post_check_pid in "${post_check_pids[@]}"; do
	if ! wait "$post_check_pid"; then
		post_check_rc=$?
	fi
done
if (( post_check_rc != 0 )); then
	exit "$post_check_rc"
fi

if [[ "$display_enabled" == true ]]; then
	std_print "✅ 已把 DisplayFeature SELinux 片段交由统一入口合并"
else
	std_print "ℹ️ 未检测到已安装 DisplayFeature rc，跳过其 SELinux 片段"
fi
if (( ${#enabled_bundle_names[@]} > 0 )); then
	std_print "✅ 已统一消费 SELinux bundle：${enabled_bundle_names[*]}"
else
	std_print "ℹ️ 未检测到完整的业务 SELinux bundle，跳过可选 bundle"
fi
std_print "✅ 已完成 vendor 来源策略与证据规则的统一合并"
std_print "✅ 已精确重标 MI-SF/DFPS 属性并同步 vendor/ODM 早期 contexts"
std_print "✅ 已移除 stale ODM precompiled sepolicy，使开机重新合成 split CIL"
