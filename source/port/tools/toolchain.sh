#!/usr/bin/env bash

# 特殊主机工具的唯一解析入口。local.properties 只保存本机绝对路径，
# 不应提交；未配置时只使用同名 PATH 命令，不探测 Snap、SDK 或用户目录。

_port_bs='\'
_port_fs='/'
_port_is_msys_win=false
case "${OSTYPE:-}" in
	msys*|cygwin*|win32*) _port_is_msys_win=true ;;
esac

_port_pwd_p() {
	local target="${1:-.}"
	local _bs='\' _fs='/'
	local out
	target="${target//"$_bs"/"$_fs"}"
	if [[ "${_port_is_msys_win:-false}" == true ]]; then
		out="$(cd -- "$target" && builtin pwd -P)" || return $?
		if [[ "$out" =~ ^/cygdrive/([A-Za-z])(/.*)?$ ]]; then
			printf '%s:%s\n' "${BASH_REMATCH[1]^}" "${BASH_REMATCH[2]:-/}"
		elif [[ "$out" =~ ^[A-Za-z]:(/.*)?$ ]]; then
			printf '%s\n' "$out"
		else
			cygpath -m -- "$out"
		fi
	else
		(cd -- "$target" && pwd -P)
	fi
}

_port_realpath() {
	realpath "$@"
}

if [[ "$_port_is_msys_win" == true ]]; then
	_port_win_arg_into() {
		local arg="$1"
		if [[ "$arg" =~ ^[A-Za-z]:/ ]]; then
			_port_win_arg_out="$arg"
			return 0
		fi
		if [[ "$arg" =~ ^/cygdrive/([A-Za-z])(/.*)?$ ]]; then
			_port_win_arg_out="${BASH_REMATCH[1]^}:${BASH_REMATCH[2]:-/}"
			return 0
		fi
		if [[ "$arg" =~ ^(--[A-Za-z0-9_.-]+=|-D[A-Za-z0-9_.-]+=)/cygdrive/([A-Za-z])(/.*)?$ ]]; then
			_port_win_arg_out="${BASH_REMATCH[1]}${BASH_REMATCH[2]^}:${BASH_REMATCH[3]:-/}"
			return 0
		fi
		if [[ "$arg" =~ ^(--[A-Za-z0-9_.-]+=|-D[A-Za-z0-9_.-]+=)[A-Za-z]:/ ]]; then
			_port_win_arg_out="$arg"
			return 0
		fi
		if [[ "$arg" =~ ^(/tmp(/.*)?|/tools(/.*)?|/usr(/.*)?|/bin(/.*)?|/etc(/.*)?|/var(/.*)?|/dev(/.*)?)$ ]]; then
			_port_win_arg_out="$(cygpath -m -- "$arg")"
			return 0
		fi
		if [[ "$arg" =~ ^/([A-Za-z])(/.*)?$ ]] && [[ -d "/${BASH_REMATCH[1]}" ]]; then
			_port_win_arg_out="$(cygpath -m -- "$arg")"
			return 0
		fi
		if [[ "$arg" == /* && -e "$arg" ]]; then
			_port_win_arg_out="$(cygpath -m -- "$arg")"
			return 0
		fi
		if [[ "$arg" =~ ^(--[A-Za-z0-9_.-]+=|-D[A-Za-z0-9_.-]+=)(/tmp(/.*)?|/tools(/.*)?|/usr(/.*)?|/bin(/.*)?|/etc(/.*)?|/var(/.*)?|/dev(/.*)?)$ ]]; then
			_port_win_arg_out="${BASH_REMATCH[1]}$(cygpath -m -- "${BASH_REMATCH[2]}")"
			return 0
		fi
		if [[ "$arg" =~ ^(--[A-Za-z0-9_.-]+=|-D[A-Za-z0-9_.-]+=)(/([A-Za-z])(/.*)?)$ ]] && [[ -d "/${BASH_REMATCH[3]}" ]]; then
			_port_win_arg_out="${BASH_REMATCH[1]}$(cygpath -m -- "${BASH_REMATCH[2]}")"
			return 0
		fi
		_port_win_arg_out="$arg"
	}

	_port_win_arg() {
		local _port_win_arg_out
		_port_win_arg_into "$1"
		printf '%s\n' "$_port_win_arg_out"
	}

	_port_find_win_python() {
		local cand
		local _bs='\' _fs='/'
		if [[ -n "${OP13_RUNTIME_ROOT:-}" ]]; then
			cand="${OP13_RUNTIME_ROOT//"$_bs"/"$_fs"}/tools/python/python.exe"
			if [[ -x "$cand" ]]; then
				printf '%s\n' "$cand"
				return 0
			fi
		fi
		while IFS= read -r cand; do
			[[ "$cand" == */WindowsApps/* ]] && continue
			if [[ -x "$cand" ]]; then
				printf '%s\n' "$cand"
				return 0
			fi
		done < <(type -aP python3 python 2>/dev/null || true)
		return 1
	}

	_port_refresh_tool_cache() {
		if [[ "${_PORT_TOOL_CACHE_PATH:-}" == "$PATH" && -n "${_PORT_WIN_PYTHON_EXE:-}" ]]; then
			return 0
		fi
		_PORT_WIN_PYTHON_EXE="$(_port_find_win_python 2>/dev/null || true)"
		_PORT_JAVA_EXE="$(type -P java 2>/dev/null || true)"
		_PORT_JAVAC_EXE="$(type -P javac 2>/dev/null || true)"
		_PORT_TOOL_CACHE_PATH="$PATH"
		export _PORT_WIN_PYTHON_EXE _PORT_JAVA_EXE _PORT_JAVAC_EXE _PORT_TOOL_CACHE_PATH
	}

	_port_refresh_tool_cache

	python3() {
		local py_bin
		if [[ "${_PORT_TOOL_CACHE_PATH:-}" == "$PATH" && -n "${_PORT_WIN_PYTHON_EXE:-}" ]]; then
			py_bin="$_PORT_WIN_PYTHON_EXE"
		else
			py_bin="$(_port_find_win_python)" || {
				printf '! 缺少可用的 Windows Python 解释器\n' >&2
				return 127
			}
			_PORT_WIN_PYTHON_EXE="$py_bin"
		fi
		local -a translated=()
		local skip_next=false arg _port_win_arg_out
		for arg in "$@"; do
			if [[ "$skip_next" == true ]]; then
				translated+=("$arg")
				skip_next=false
				continue
			fi
			if [[ "$arg" == "-c" ]]; then
				translated+=("-c")
				skip_next=true
				continue
			fi
			if [[ "$arg" == /* || "$arg" == --*=/* || "$arg" == -D*=/* ]]; then
				_port_win_arg_into "$arg"
				translated+=("$_port_win_arg_out")
			else
				translated+=("$arg")
			fi
		done
		PYTHONUTF8=1 "$py_bin" "${translated[@]}"
	}

	java() {
		local java_bin
		if [[ "${_PORT_TOOL_CACHE_PATH:-}" == "$PATH" && -n "${_PORT_JAVA_EXE:-}" ]]; then
			java_bin="$_PORT_JAVA_EXE"
		else
			java_bin="$(type -P java 2>/dev/null || true)"
			[[ -n "$java_bin" ]] || return 127
			_PORT_JAVA_EXE="$java_bin"
		fi
		local -a translated=()
		local arg _port_win_arg_out
		for arg in "$@"; do
			if [[ "$arg" == /* || "$arg" == --*=/* || "$arg" == -D*=/* ]]; then
				_port_win_arg_into "$arg"
				translated+=("$_port_win_arg_out")
			else
				translated+=("$arg")
			fi
		done
		"$java_bin" -Dfile.encoding=UTF-8 "${translated[@]}"
	}

	javac() {
		local javac_bin
		if [[ "${_PORT_TOOL_CACHE_PATH:-}" == "$PATH" && -n "${_PORT_JAVAC_EXE:-}" ]]; then
			javac_bin="$_PORT_JAVAC_EXE"
		else
			javac_bin="$(type -P javac 2>/dev/null || true)"
			[[ -n "$javac_bin" ]] || return 127
			_PORT_JAVAC_EXE="$javac_bin"
		fi
		local -a translated=()
		local arg _port_win_arg_out
		for arg in "$@"; do
			if [[ "$arg" == /* || "$arg" == --*=/* || "$arg" == -D*=/* ]]; then
				_port_win_arg_into "$arg"
				translated+=("$_port_win_arg_out")
			else
				translated+=("$arg")
			fi
		done
		"$javac_bin" -J-Dfile.encoding=UTF-8 "${translated[@]}"
	}

	realpath() {
		local out line d parent_m
		out="$(command realpath "$@")" || return $?
		if [[ -z "$out" ]]; then
			return 0
		fi
		while IFS= read -r line; do
			if [[ "$line" =~ ^[A-Za-z]:/ ]]; then
				printf '%s\n' "$line"
			elif [[ "$line" =~ ^/cygdrive/([A-Za-z])(/.*)?$ ]]; then
				d="${BASH_REMATCH[1]^}"
				printf '%s:%s\n' "$d" "${BASH_REMATCH[2]:-/}"
			elif [[ "$line" == /*/* ]]; then
				parent_m="$(cygpath -m -- "${line%/*}")"
				printf '%s/%s\n' "${parent_m%/}" "${line##*/}"
			else
				cygpath -m -- "$line"
			fi
		done <<< "$out"
	}

	pwd() {
		local out
		out="$(builtin pwd "$@")" || return $?
		if [[ "$out" =~ ^/cygdrive/([A-Za-z])(/.*)?$ ]]; then
			printf '%s:%s\n' "${BASH_REMATCH[1]^}" "${BASH_REMATCH[2]:-/}"
		elif [[ "$out" =~ ^[A-Za-z]:(/.*)?$ ]]; then
			printf '%s\n' "$out"
		else
			cygpath -m -- "$out"
		fi
	}

	chown() {
		return 0
	}

	TMPDIR="${TMPDIR:-${TMP:-${TEMP:-/tmp}}}"
	TMPDIR="${TMPDIR//"$_port_bs"/"$_port_fs"}"
	if [[ ! "$TMPDIR" =~ ^[A-Za-z]:/ ]]; then
		_port_win_arg_into "$TMPDIR"
		TMPDIR="$_port_win_arg_out"
	fi
	export TMPDIR

	export -f _port_win_arg_into _port_win_arg _port_find_win_python _port_refresh_tool_cache python3 java javac realpath pwd chown
fi

_port_toolchain_src="${BASH_SOURCE[0]//"$_port_bs"/"$_port_fs"}"
if [[ "$_port_toolchain_src" == */* ]]; then
	_port_toolchain_src_dir="${_port_toolchain_src%/*}"
	[[ -n "$_port_toolchain_src_dir" ]] || _port_toolchain_src_dir="/"
else
	_port_toolchain_src_dir="."
fi
_port_toolchain_dir=$(_port_pwd_p "$_port_toolchain_src_dir")
_port_toolchain_root=$(_port_pwd_p "$_port_toolchain_dir/..")
_port_toolchain_properties="$_port_toolchain_root/local.properties"

declare -A _port_toolchain_paths=()
_port_toolchain_loaded=false
declare -a PORT_TOOL_APKTOOL_COMMAND=()
PORT_TOOL_ZIPALIGN=""
PORT_TOOL_AVBTOOL=""
PORT_TOOL_DDK=""
PORT_TOOL_NDK=""

toolchain_fail() {
	printf '! %s\n' "$*" >&2
	return 1
}

toolchain_load_local_properties() {
	local line key value line_number=0

	if [[ "$_port_toolchain_loaded" == true ]]; then
		return 0
	fi
	_port_toolchain_loaded=true
	[[ -e "$_port_toolchain_properties" ]] || return 0
	[[ -f "$_port_toolchain_properties" && ! -L "$_port_toolchain_properties" ]] || {
		toolchain_fail "local.properties 必须是普通文件：$_port_toolchain_properties"
		return 1
	}
	while IFS= read -r line || [[ -n "$line" ]]; do
		line_number=$((line_number + 1))
		line="${line%$'\r'}"
		[[ -z "$line" || "$line" == \#* ]] && continue
		if [[ ! "$line" =~ ^([a-z_]+)=(.+)$ ]]; then
			toolchain_fail "local.properties 第 $line_number 行格式无效，应为 key=/绝对路径"
			return 1
		fi
		key="${BASH_REMATCH[1]}"
		value="${BASH_REMATCH[2]}"
		case "$key" in
			apktool|zipalign|avbtool|ddk|ndk) ;;
			*)
				toolchain_fail "local.properties 第 $line_number 行包含不支持的工具：$key"
				return 1
				;;
		esac
		if [[ "$value" != /* && ! ( "$_port_is_msys_win" == true && "$value" =~ ^[A-Za-z]:[/\\] ) ]]; then
			toolchain_fail "local.properties 第 $line_number 行必须指定绝对路径：$key"
			return 1
		fi
		if [[ "$_port_is_msys_win" == true ]]; then
			value="${value//"$_port_bs"/"$_port_fs"}"
			if [[ "$value" == /root/oneplus13-hyperos4-work/* && ! -e /root/oneplus13-hyperos4-work ]]; then
				if [[ "$key" == "apktool" && "$value" == /root/oneplus13-hyperos4-work/port/* ]]; then
					value="$_port_toolchain_root/${value#/root/oneplus13-hyperos4-work/port/}"
				else
					continue
				fi
			fi
		fi
		if [[ -v "_port_toolchain_paths[$key]" ]]; then
			toolchain_fail "local.properties 重复指定工具：$key"
			return 1
		fi
		_port_toolchain_paths["$key"]="$value"
	done < "$_port_toolchain_properties"
}

toolchain_resolve_executable() {
	local tool_name="${1:-}"
	local configured_path=""
	local resolved_path=""

	case "$tool_name" in
		zipalign|avbtool|ddk) ;;
		*) toolchain_fail "不支持解析的特殊工具：$tool_name"; return 1 ;;
	esac
	toolchain_load_local_properties || return 1
	configured_path="${_port_toolchain_paths[$tool_name]:-}"
	if [[ -n "$configured_path" ]]; then
		[[ -f "$configured_path" && ! -L "$configured_path" && -x "$configured_path" ]] || {
			toolchain_fail "local.properties 中的 $tool_name 不可执行：$configured_path"
			return 1
		}
		printf '%s\n' "$configured_path"
		return 0
	fi
	resolved_path="$(command -v -- "$tool_name" 2>/dev/null || true)"
	[[ -n "$resolved_path" ]] || {
		toolchain_fail "缺少特殊工具 $tool_name；请写入 $_port_toolchain_properties"
		return 1
	}
	if [[ "$_port_is_msys_win" == true ]]; then
		local _port_win_arg_out
		_port_win_arg_into "$resolved_path"
		resolved_path="$_port_win_arg_out"
		[[ -f "$resolved_path" || ! -f "${resolved_path}.exe" ]] || resolved_path="${resolved_path}.exe"
	fi
	printf '%s\n' "$resolved_path"
}

toolchain_android_sdk_roots() {
	local variable_name raw_path resolved_path
	declare -A seen_paths=()

	for variable_name in ANDROID_SDK ANDROID_SDK_ROOT ANDROID_HOME; do
		raw_path="${!variable_name:-}"
		[[ -n "$raw_path" && -d "$raw_path" ]] || continue
		resolved_path="$(_port_pwd_p "$raw_path")" || continue
		[[ -v "seen_paths[$resolved_path]" ]] && continue
		seen_paths["$resolved_path"]=1
		printf '%s\n' "$resolved_path"
	done
}

toolchain_resolve_apktool() {
	local configured_path=""
	local resolved_path=""

	toolchain_load_local_properties || return 1
	configured_path="${_port_toolchain_paths[apktool]:-}"
	# shellcheck disable=SC2034 # source 后由调用补丁读取该命令数组。
	PORT_TOOL_APKTOOL_COMMAND=()
	if [[ -z "$configured_path" && -f "$_port_toolchain_root/host_tools/apktool_3.0.3.jar" ]]; then
		configured_path="$_port_toolchain_root/host_tools/apktool_3.0.3.jar"
		_port_toolchain_paths[apktool]="$configured_path"
	fi
	if [[ -n "$configured_path" ]]; then
		[[ -f "$configured_path" && ! -L "$configured_path" && -r "$configured_path" ]] || {
			toolchain_fail "local.properties 中的 apktool 不可读取：$configured_path"
			return 1
		}
		if [[ "$configured_path" == *.jar ]]; then
			command -v java >/dev/null 2>&1 || {
				toolchain_fail "apktool JAR 需要 PATH 中的 java"
				return 1
			}
			PORT_TOOL_APKTOOL_COMMAND=(java -jar "$configured_path")
		else
			[[ -x "$configured_path" ]] || {
				toolchain_fail "local.properties 中的 apktool 不可执行：$configured_path"
				return 1
			}
			PORT_TOOL_APKTOOL_COMMAND=("$configured_path")
		fi
		return 0
	fi
	resolved_path="$(command -v apktool 2>/dev/null || true)"
	[[ -n "$resolved_path" ]] || {
		toolchain_fail "缺少特殊工具 apktool；请写入 $_port_toolchain_properties"
		return 1
	}
	if [[ "$_port_is_msys_win" == true ]]; then
		local _port_win_arg_out
		_port_win_arg_into "$resolved_path"
		resolved_path="$_port_win_arg_out"
		[[ -f "$resolved_path" || ! -f "${resolved_path}.exe" ]] || resolved_path="${resolved_path}.exe"
	fi
	# shellcheck disable=SC2034 # source 后由调用补丁读取该命令数组。
	PORT_TOOL_APKTOOL_COMMAND=("$resolved_path")
}

toolchain_resolve_zipalign() {
	local configured_path=""
	local sdk_root candidate_path resolved_path

	toolchain_load_local_properties || return 1
	configured_path="${_port_toolchain_paths[zipalign]:-}"
	if [[ -n "$configured_path" ]]; then
		[[ -f "$configured_path" && ! -L "$configured_path" && -x "$configured_path" ]] || {
			toolchain_fail "local.properties 中的 zipalign 不可执行：$configured_path"
			return 1
		}
		PORT_TOOL_ZIPALIGN="$configured_path"
		return 0
	fi
	while IFS= read -r sdk_root; do
		candidate_path="$(find "$sdk_root/build-tools" -mindepth 2 -maxdepth 2 \
			-type f \( -name zipalign -o -name zipalign.exe \) -perm -u+x -print 2>/dev/null | LC_ALL=C sort -V | tail -n 1)"
		if [[ -n "$candidate_path" ]]; then
			if [[ "$_port_is_msys_win" == true ]]; then
				local _port_win_arg_out
				_port_win_arg_into "$candidate_path"
				candidate_path="$_port_win_arg_out"
			fi
			PORT_TOOL_ZIPALIGN="$candidate_path"
			return 0
		fi
	done < <(toolchain_android_sdk_roots)
	resolved_path="$(command -v zipalign 2>/dev/null || true)"
	[[ -n "$resolved_path" ]] || {
		toolchain_fail "缺少 zipalign；请设置 ANDROID_SDK、ANDROID_SDK_ROOT、ANDROID_HOME 或 local.properties"
		return 1
	}
	if [[ "$_port_is_msys_win" == true ]]; then
		local _port_win_arg_out
		_port_win_arg_into "$resolved_path"
		resolved_path="$_port_win_arg_out"
		[[ -f "$resolved_path" || ! -f "${resolved_path}.exe" ]] || resolved_path="${resolved_path}.exe"
	fi
	# shellcheck disable=SC2034 # source 后由调用补丁读取该路径。
	PORT_TOOL_ZIPALIGN="$resolved_path"
}

toolchain_resolve_avbtool() {
	# shellcheck disable=SC2034 # source 后由调用补丁读取该路径。
	PORT_TOOL_AVBTOOL="$(toolchain_resolve_executable avbtool)" || return 1
}

toolchain_resolve_ddk() {
	# shellcheck disable=SC2034 # source 后由调用补丁读取该路径。
	PORT_TOOL_DDK="$(toolchain_resolve_executable ddk)" || return 1
}

toolchain_resolve_ndk() {
	local configured_path=""
	local variable_name raw_path sdk_root candidate_path

	toolchain_load_local_properties || return 1
	configured_path="${_port_toolchain_paths[ndk]:-}"
	if [[ -n "$configured_path" ]]; then
		[[ -d "$configured_path" && ! -L "$configured_path" ]] || {
			toolchain_fail "local.properties 中的 ndk 不是普通目录：$configured_path"
			return 1
		}
		PORT_TOOL_NDK="$configured_path"
		return 0
	fi
	for variable_name in NDK_HOME ANDROID_NDK_HOME ANDROID_NDK_ROOT; do
		raw_path="${!variable_name:-}"
		[[ -n "$raw_path" && -d "$raw_path" ]] || continue
		PORT_TOOL_NDK="$(_port_pwd_p "$raw_path")"
		return 0
	done
	while IFS= read -r sdk_root; do
		candidate_path="$(find "$sdk_root/ndk" -mindepth 1 -maxdepth 1 \
			-type d -print 2>/dev/null | LC_ALL=C sort -V | tail -n 1)"
		if [[ -n "$candidate_path" ]]; then
			if [[ "$_port_is_msys_win" == true ]]; then
				local _port_win_arg_out
				_port_win_arg_into "$candidate_path"
				candidate_path="$_port_win_arg_out"
			fi
			# shellcheck disable=SC2034 # source 后由调用补丁读取该目录。
			PORT_TOOL_NDK="$candidate_path"
			return 0
		fi
	done < <(toolchain_android_sdk_roots)
	toolchain_fail "缺少 NDK；请设置 NDK_HOME、ANDROID_NDK_HOME、ANDROID_NDK_ROOT、ANDROID_SDK、ANDROID_SDK_ROOT、ANDROID_HOME 或 local.properties"
	return 1
}
