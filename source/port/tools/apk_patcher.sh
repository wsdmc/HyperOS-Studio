#!/usr/bin/env bash

# 通用 APK/JAR 解包事务辅助。补丁脚本只负责修改 SESSION_DECODE_DIR 中的
# 目标文件；本文件负责一次解包、补丁级快照、失败回滚和最终一次回编译。

_port_bs='\'
_port_fs='/'
_apk_patcher_src="${BASH_SOURCE[0]//"$_port_bs"/"$_port_fs"}"
if [[ "$_apk_patcher_src" == */* ]]; then
	_apk_patcher_src_dir="${_apk_patcher_src%/*}"
	[[ -n "$_apk_patcher_src_dir" ]] || _apk_patcher_src_dir="/"
else
	_apk_patcher_src_dir="."
fi
# shellcheck source=toolchain.sh
# shellcheck disable=SC1091 # 工具目录由当前脚本的运行时绝对路径定位。
source "$_apk_patcher_src_dir/toolchain.sh"
APK_PATCHER_DIR=$(_port_pwd_p "$_apk_patcher_src_dir")
APK_PATCHER_SIGNING_TOOL="$APK_PATCHER_DIR/apk_signing_block.py"
APK_PATCHER_PATH_TOOL="$APK_PATCHER_DIR/apk_patcher_paths.py"
APK_PATCHER_FASTZIP_TOOL="$APK_PATCHER_DIR/apk_patcher_fastzip.py"

apk_patcher_fail() {
	printf '[!] %s\n' "$*" >&2
	return 1
}

apk_patcher_require() {
	command -v "$1" >/dev/null 2>&1 || apk_patcher_fail "缺少依赖命令：$1"
}

apk_patcher_guard() {
	PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_PATH_TOOL" "$@"
}

_apk_patcher_run_apktool() {
	local cmd0="${APK_PATCHER_APKTOOL_COMMAND[0]:-}"
	local base="${cmd0##*/}"
	base="${base,,}"
	if [[ "$base" == "java" || "$base" == "java.exe" ]]; then
		local existing="${APK_PATCHER_APKTOOL_COMMAND[*]} ${JAVA_TOOL_OPTIONS:-}"
		local -a jvm_flags=()
		[[ "$existing" == *-Xms* ]] || jvm_flags+=("-Xms256m")
		[[ "$existing" == *-Xmx* ]] || jvm_flags+=("-Xmx1536m")
		[[ "$existing" == *-XX:+Use*GC* ]] || jvm_flags+=("-XX:+UseParallelGC")
		[[ "$existing" == *TieredStopAtLevel* ]] || jvm_flags+=("-XX:TieredStopAtLevel=1")
		"$cmd0" "${jvm_flags[@]}" "${APK_PATCHER_APKTOOL_COMMAND[@]:1}" "$@"
	else
		"${APK_PATCHER_APKTOOL_COMMAND[@]}" "$@"
	fi
}

apk_patcher_entry_count() {
	local archive_path="${1:-}"
	local entry="${2:-}"
	PYTHONDONTWRITEBYTECODE=1 python3 - "$archive_path" "$entry" <<'PY'
import sys
import zipfile

archive_path, entry = sys.argv[1:]
try:
    with zipfile.ZipFile(archive_path) as archive:
        names = [info.filename for info in archive.infolist()]
        if len(names) != len(set(names)):
            raise ValueError("ZIP contains duplicate member names")
        print(sum(name == entry for name in names))
except (OSError, EOFError, IndexError, MemoryError, OverflowError, RuntimeError,
        ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as error:
    print(f"无法读取归档：{archive_path}：{error}", file=sys.stderr)
    raise SystemExit(1)
PY
}

apk_patcher_compare_contract() {
	local before_path="${1:-}"
	local after_path="${2:-}"
	local excluded_entries_file="${3:-}"
	local -a cmd=(python3 "$APK_PATCHER_FASTZIP_TOOL" compare-contract "$before_path" "$after_path")
	if [[ -n "$excluded_entries_file" ]]; then
		cmd+=(--allow-file "$excluded_entries_file")
	fi
	PYTHONDONTWRITEBYTECODE=1 "${cmd[@]}"
}

apk_patcher_resolve_apktool() {
	toolchain_resolve_apktool || return 1
	APK_PATCHER_APKTOOL_COMMAND=("${PORT_TOOL_APKTOOL_COMMAND[@]}")
}

_apk_patcher_detect_standard_jars() {
	_APK_PATCHER_STD_JAVA=""
	_APK_PATCHER_STD_APKTOOL_JAR=""
	_APK_PATCHER_STD_DEX_WORKER_JAR=""
	local n="${#APK_PATCHER_APKTOOL_COMMAND[@]}"
	(( n >= 3 )) || return 1
	local cmd0="${APK_PATCHER_APKTOOL_COMMAND[0]}"
	local base="${cmd0##*/}"
	base="${base,,}"
	[[ "$base" == "java" || "$base" == "java.exe" ]] || return 1
	local i jar_path=""
	for (( i = 1; i < n - 1; i++ )); do
		if [[ "${APK_PATCHER_APKTOOL_COMMAND[$i]}" == "-jar" ]]; then
			jar_path="${APK_PATCHER_APKTOOL_COMMAND[$((i + 1))]}"
			break
		fi
	done
	[[ -n "$jar_path" ]] || return 1
	local jar_base="${jar_path##*/}"
	jar_base="${jar_base,,}"
	[[ "$jar_base" == apktool*.jar && -f "$jar_path" && ! -L "$jar_path" ]] || return 1
	local worker_cand="${jar_path%/*}/dex_worker.jar"
	if [[ ! -f "$worker_cand" || -L "$worker_cand" ]]; then
		worker_cand="$APK_PATCHER_DIR/../host_tools/dex_worker.jar"
	fi
	[[ -f "$worker_cand" && ! -L "$worker_cand" ]] || return 1
	_APK_PATCHER_STD_JAVA="$cmd0"
	_APK_PATCHER_STD_APKTOOL_JAR="$jar_path"
	_APK_PATCHER_STD_DEX_WORKER_JAR="$worker_cand"
	return 0
}

apk_patcher_resolve_zipalign() {
	toolchain_resolve_zipalign || return 1
	APK_PATCHER_ZIPALIGN_COMMAND="$PORT_TOOL_ZIPALIGN"
}

apk_patcher_open() {
	local session_dir="${1:-}"
	local archive_path="${2:-}"
	local archive_kind="${3:-apk}"
	local absolute_path

	session_dir="${session_dir//"$_port_bs"/"$_port_fs"}"
	archive_path="${archive_path//"$_port_bs"/"$_port_fs"}"
	[[ "$archive_kind" == apk || "$archive_kind" == jar ]] || { apk_patcher_fail "不支持的归档类型：$archive_kind"; return 1; }
	apk_patcher_guard open "$session_dir" "$archive_path" || return 1
	session_dir=$(_port_pwd_p "$session_dir") || return 1
	absolute_path=$(_port_pwd_p "$(dirname -- "$archive_path")")/$(basename -- "$archive_path")
	apk_patcher_require cp && apk_patcher_require find && apk_patcher_require mkdir && apk_patcher_require mktemp && apk_patcher_require mv && apk_patcher_require python3 && apk_patcher_require rm && apk_patcher_require unzip && apk_patcher_require zip || return 1
	apk_patcher_resolve_apktool || return 1
	if _apk_patcher_detect_standard_jars; then
		PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" dex-open \
			"$session_dir" "$absolute_path" "$archive_kind" \
			--apktool-jar "$_APK_PATCHER_STD_APKTOOL_JAR" \
			--dex-worker-jar "$_APK_PATCHER_STD_DEX_WORKER_JAR" \
			--java-exe "$_APK_PATCHER_STD_JAVA" \
			--targets "${APK_PATCHER_TARGET_CLASSES:-}" || return 1
	elif [[ -f "$session_dir/ready" ]]; then
		local recorded_archive recorded_kind
		recorded_archive="$(<"$session_dir/archive.path")"
		recorded_archive="${recorded_archive%$'\r'}"
		recorded_archive="${recorded_archive//"$_port_bs"/"$_port_fs"}"
		recorded_kind="$(<"$session_dir/archive.kind")"
		recorded_kind="${recorded_kind%$'\r'}"
		[[ "$recorded_archive" == "$absolute_path" ]] || { apk_patcher_fail "会话归档目标不一致：$absolute_path"; return 1; }
		[[ "$recorded_kind" == "$archive_kind" ]] || { apk_patcher_fail "会话归档类型不一致：$archive_kind"; return 1; }
	else
		PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" rmtree --contents-only "$session_dir" >/dev/null 2>&1 || return 1
		printf '%s\n' "$absolute_path" > "$session_dir/archive.path"
		printf '%s\n' "$archive_kind" > "$session_dir/archive.kind"
		cp -a -- "$absolute_path" "$session_dir/original.archive" || return 1
		_apk_patcher_run_apktool d -j 4 -f -r -o "$session_dir/decoded" "$absolute_path" || return 1
		touch "$session_dir/ready"
	fi
	SESSION_DIR="$session_dir"
	SESSION_ARCHIVE_PATH="$absolute_path"
	SESSION_ARCHIVE_KIND="$archive_kind"
	SESSION_DECODE_DIR="$session_dir/decoded"
	export SESSION_DIR SESSION_ARCHIVE_PATH SESSION_ARCHIVE_KIND SESSION_DECODE_DIR
}

apk_patcher_snapshot() {
	local snapshot_dir="$SESSION_DIR/snapshot"
	apk_patcher_guard snapshot "$SESSION_DIR" "$SESSION_DECODE_DIR" "$snapshot_dir" || return 1
	[[ -d "$SESSION_DECODE_DIR" ]] || apk_patcher_fail '共享解包目录不存在'
	if [[ -e "$snapshot_dir" ]]; then
		PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" rmtree "$snapshot_dir" >/dev/null 2>&1 || return 1
	fi
	PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" copy-tree "$SESSION_DECODE_DIR" "$snapshot_dir" || return 1
	if [[ -f "$SESSION_DIR/changed.entries" ]]; then
		cp -p -- "$SESSION_DIR/changed.entries" "$snapshot_dir.changed.entries"
	else
		rm -f -- "$snapshot_dir.changed.entries"
	fi
	if [[ -f "$SESSION_DIR/.dex-api.json" ]]; then
		cp -p -- "$SESSION_DIR/.dex-api.json" "$snapshot_dir.dex-api.json"
	else
		rm -f -- "$snapshot_dir.dex-api.json"
	fi
	SESSION_SNAPSHOT_DIR="$snapshot_dir"
}

apk_patcher_rollback() {
	local status="${1:-1}"
	apk_patcher_guard snapshot "$SESSION_DIR" "$SESSION_DECODE_DIR" "${SESSION_SNAPSHOT_DIR:-$SESSION_DIR/snapshot}" || return "$status"
	[[ -d "${SESSION_SNAPSHOT_DIR:-}" ]] || return "$status"
	PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" rmtree "$SESSION_DECODE_DIR" >/dev/null 2>&1 || true
	mv -- "$SESSION_SNAPSHOT_DIR" "$SESSION_DECODE_DIR" || return "$status"
	if [[ -f "$SESSION_SNAPSHOT_DIR.changed.entries" ]]; then
		mv -- "$SESSION_SNAPSHOT_DIR.changed.entries" "$SESSION_DIR/changed.entries" || return "$status"
	else
		rm -f -- "$SESSION_DIR/changed.entries"
	fi
	if [[ -f "$SESSION_SNAPSHOT_DIR.dex-api.json" ]]; then
		mv -- "$SESSION_SNAPSHOT_DIR.dex-api.json" "$SESSION_DIR/.dex-api.json" || return "$status"
	else
		rm -f -- "$SESSION_DIR/.dex-api.json"
	fi
	return "$status"
}

apk_patcher_record_entry() {
	local entry="${1:-}"
	apk_patcher_guard entry "$SESSION_DIR" "$entry" || return 1
	touch "$SESSION_DIR/changed.entries"
	if ! grep -Fqx -- "$entry" "$SESSION_DIR/changed.entries"; then
		printf '%s\n' "$entry" >> "$SESSION_DIR/changed.entries"
	fi
}

apk_patcher_finalize() {
	if [[ "${_port_is_msys_win:-false}" == true ]]; then
		local _bs='\' _fs='/'
		SESSION_DIR="${SESSION_DIR//"$_bs"/"$_fs"}"
		SESSION_DIR="$(_port_pwd_p "$SESSION_DIR")" || return 1
		SESSION_ARCHIVE_PATH="${SESSION_ARCHIVE_PATH//"$_bs"/"$_fs"}"
		SESSION_DECODE_DIR="${SESSION_DECODE_DIR//"$_bs"/"$_fs"}"
		if [[ "$SESSION_DECODE_DIR" == /* ]]; then
			_port_win_arg_into "$SESSION_DECODE_DIR"
			SESSION_DECODE_DIR="$_port_win_arg_out"
		fi
		if [[ "$SESSION_ARCHIVE_PATH" == /* ]]; then
			_port_win_arg_into "$SESSION_ARCHIVE_PATH"
			SESSION_ARCHIVE_PATH="$_port_win_arg_out"
		fi
	fi
	local rebuilt="$SESSION_DIR/rebuilt.archive"
	local patched="$SESSION_DIR/patched.archive"
	local aligned="$SESSION_DIR/aligned.archive"
	local entry entry_file entries replacement
	local fast_built=false
	local -a entry_list=()
	local -a replace_args=()

	apk_patcher_require grep && apk_patcher_require cmp || return 1
	apk_patcher_guard finalize "$SESSION_DIR" "$SESSION_ARCHIVE_PATH" "$SESSION_ARCHIVE_KIND" "$SESSION_DECODE_DIR" || return 1
	[[ ! -f "$SESSION_DIR/finalized" ]] || return 0
	[[ -s "$SESSION_DIR/changed.entries" ]] || return 0
	entries=$(<"$SESSION_DIR/changed.entries")
	if _apk_patcher_detect_standard_jars; then
		if PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" dex-build-session \
			"$SESSION_DIR" "$SESSION_DECODE_DIR" \
			--apktool-jar "$_APK_PATCHER_STD_APKTOOL_JAR" \
			--dex-worker-jar "$_APK_PATCHER_STD_DEX_WORKER_JAR" \
			--java-exe "$_APK_PATCHER_STD_JAVA"; then
			fast_built=true
		fi
	fi
	if [[ "$fast_built" != true ]]; then
		_apk_patcher_run_apktool b -j 4 -o "$rebuilt" "$SESSION_DECODE_DIR" || return 1
		apk_patcher_guard files "$rebuilt" "$SESSION_DIR/original.archive" "$patched" || return 1
		while IFS= read -r entry; do
			entry="${entry%$'\r'}"
			[[ -n "$entry" ]] || continue
			apk_patcher_guard entry "$SESSION_DIR" "$entry" || return 1
			entry_list+=("$entry")
		done <<< "$entries"
		PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" extract-entries \
			"$rebuilt" "$SESSION_DIR" "${entry_list[@]}" || return 1
	fi

	while IFS= read -r entry; do
		entry="${entry%$'\r'}"
		[[ -n "$entry" ]] || continue
		apk_patcher_guard entry "$SESSION_DIR" "$entry" || return 1
		entry_file="$SESSION_DIR/$entry"
		[[ -s "$entry_file" ]] || { apk_patcher_fail "回编译结果中的条目为空：$entry"; return 1; }
		replace_args+=(--replace "$entry=$entry_file")
	done <<< "$entries"

	if [[ "$SESSION_ARCHIVE_KIND" == apk ]]; then
		apk_patcher_guard files "$aligned" "$patched" "$SESSION_DIR/signing.before" || return 1
		PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" patch \
			"$SESSION_DIR/original.archive" "$patched" \
			--replace-compression stored \
			--align 4 --page-align 16384 \
			--signing-block-mode required \
			--write-signing-block "$SESSION_DIR/signing.before" \
			--require-nonempty \
			--verify-contract \
			--allow-file "$SESSION_DIR/changed.entries" \
			"${replace_args[@]}" || return 1
	else
		apk_patcher_guard files "$patched" || return 1
		PYTHONDONTWRITEBYTECODE=1 python3 "$APK_PATCHER_FASTZIP_TOOL" patch \
			"$SESSION_DIR/original.archive" "$patched" \
			--replace-compression stored \
			--align 1 --page-align 1 \
			--signing-block-mode none \
			--require-nonempty \
			--verify-contract \
			--allow-file "$SESSION_DIR/changed.entries" \
			"${replace_args[@]}" || return 1
	fi
	apk_patcher_guard files "$patched" "$SESSION_ARCHIVE_PATH" "$SESSION_DIR/finalized" || return 1
	cp --attributes-only --preserve=all -- "$SESSION_ARCHIVE_PATH" "$patched" || return 1
	replacement=$(mktemp "$(dirname -- "$SESSION_ARCHIVE_PATH")/.$(basename -- "$SESSION_ARCHIVE_PATH").patch.XXXXXX") || return 1
	apk_patcher_guard files "$replacement" "$SESSION_ARCHIVE_PATH" || return 1
	if ! cp -a -- "$patched" "$replacement" || ! mv -fT -- "$replacement" "$SESSION_ARCHIVE_PATH"; then
		rm -f -- "$replacement"
		return 1
	fi
	touch "$SESSION_DIR/finalized"
}

if [[ "${BASH_SOURCE[0]}" == "$0" && "${1:-}" == "finalize" ]]; then
	(( $# == 2 )) || { apk_patcher_fail "用法：$0 finalize <session-dir>"; exit 1; }
	apk_patcher_require cmp || exit 1
	apk_patcher_require find || exit 1
	apk_patcher_require grep || exit 1
	apk_patcher_require python3 || exit 1
	apk_patcher_require unzip || exit 1
	apk_patcher_require zip || exit 1
	apk_patcher_resolve_apktool || exit 1
	SESSION_DIR="${2//"$_port_bs"/"$_port_fs"}"
	SESSION_DIR="$(_port_pwd_p "$SESSION_DIR")" || exit 1
	apk_patcher_guard session "$SESSION_DIR" || exit 1
	[[ -f "$SESSION_DIR/archive.path" ]] || { apk_patcher_fail "会话不存在：$SESSION_DIR"; exit 1; }
	SESSION_ARCHIVE_PATH=$(<"$SESSION_DIR/archive.path")
	SESSION_ARCHIVE_PATH="${SESSION_ARCHIVE_PATH%$'\r'}"
	SESSION_ARCHIVE_PATH="${SESSION_ARCHIVE_PATH//"$_port_bs"/"$_port_fs"}"
	SESSION_ARCHIVE_KIND=$(<"$SESSION_DIR/archive.kind")
	SESSION_ARCHIVE_KIND="${SESSION_ARCHIVE_KIND%$'\r'}"
	SESSION_DECODE_DIR="$SESSION_DIR/decoded"
	apk_patcher_finalize || exit 1
	exit $?
fi
