#!/usr/bin/env bash
set -Eeuo pipefail

XTS_CLASS_PATH='com/android/phone/XtsApp.smali'
SCREEN_STATUS_CLASS_PATH='com/xiaomi/mirilhook/MiRilHook.smali'
PATCHER_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PORT_ROOT=$(cd -- "$PATCHER_DIR/../.." && pwd)
# shellcheck source=../../tools/apk_patcher.sh
# shellcheck disable=SC1091 # 仓库根目录由补丁目录运行时定位。
source "$PORT_ROOT/tools/apk_patcher.sh"
if [[ "${_port_is_msys_win:-false}" == true ]]; then
    PATCHER_DIR=$(_port_pwd_p "$PATCHER_DIR")
    PORT_ROOT=$(_port_pwd_p "$PORT_ROOT")
fi
export PYTHONDONTWRITEBYTECODE=1

WORK_DIR=''

log() {
    printf '[*] %s\n' "$*"
}

fail() {
    printf '[!] %s\n' "$*" >&2
    exit 1
}

cleanup() {
    if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
        find "$WORK_DIR" -depth -delete >/dev/null 2>&1 || true
    fi
}

(( $# == 1 )) || fail "用法：$0 <TeleService.apk>"
APK_PATH=$1
[[ -f "$APK_PATH" && ! -L "$APK_PATH" ]] || fail "找不到 TeleService.apk：$APK_PATH"
APK_PATH=$(_port_pwd_p "$(dirname -- "$APK_PATH")")/$(basename -- "$APK_PATH")

apk_patcher_resolve_apktool || fail "无法解析 Apktool"
apk_patcher_resolve_zipalign || fail "无法解析 zipalign"
[[ -r "$APK_PATCHER_SIGNING_TOOL" ]] || fail "找不到 Signing Block 工具：$APK_PATCHER_SIGNING_TOOL"

WORK_DIR=$(mktemp -d "${TMPDIR:-/tmp}/fix-modem-xts.XXXXXX")
if [[ "${_port_is_msys_win:-false}" == true ]]; then
    WORK_DIR=$(_port_pwd_p "$WORK_DIR")
fi
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

SESSION_DIR="$WORK_DIR/session"
mkdir -p -- "$SESSION_DIR"
SIGNING_BLOCK_BEFORE="$WORK_DIR/apk-signing-block.before"
SIGNING_BLOCK_AFTER="$WORK_DIR/apk-signing-block.after"

log "记录原 APK 的 Signing Block"
SIGNING_BLOCK_PAIR_IDS=$(
    python3 "$APK_PATCHER_SIGNING_TOOL" extract "$APK_PATH" "$SIGNING_BLOCK_BEFORE"
)
SIGNING_BLOCK_PAIR_IDS="${SIGNING_BLOCK_PAIR_IDS%$'\r'}"
log "已保存原 APK Signing Block Pair IDs：$SIGNING_BLOCK_PAIR_IDS"

log "反编译 TeleService.apk"
apk_patcher_open "$SESSION_DIR" "$APK_PATH" apk || fail "无法打开 TeleService.apk 会话"
DECODE_DIR="$SESSION_DECODE_DIR"

locate_smali_class() {
    local class_rel=$1
    local desc=$2
    local matches=()
    local smali_dir candidate
    shopt -s nullglob
    for smali_dir in "$DECODE_DIR"/smali "$DECODE_DIR"/smali_classes*; do
        candidate="$smali_dir/$class_rel"
        if [[ -f "$candidate" && ! -L "$candidate" ]]; then
            matches+=("$candidate")
        fi
    done
    shopt -u nullglob
    (( ${#matches[@]} == 1 )) || fail "${desc} 类数量异常：期望 1 个，实际 ${#matches[@]} 个"
    printf '%s\n' "${matches[0]}"
}

XTS_SMALI_FILE=$(locate_smali_class "$XTS_CLASS_PATH" "XtsApp")
SCREEN_STATUS_SMALI_FILE=$(locate_smali_class "$SCREEN_STATUS_CLASS_PATH" "MiRilHook")

resolve_dex_entry() {
    local smali_file=$1
    local relative_smali_path=${smali_file#"$DECODE_DIR"/}
    local smali_root=${relative_smali_path%%/*}
    local dex_number

    case "$smali_root" in
        smali)
            printf '%s\n' 'classes.dex'
            ;;
        smali_classes[0-9]*)
            dex_number=${smali_root#smali_classes}
            [[ "$dex_number" =~ ^[0-9]+$ ]] || fail "无法识别 DEX 目录：$smali_root"
            printf 'classes%s.dex\n' "$dex_number"
            ;;
        *)
            fail "无法从目录识别目标 DEX：$smali_root"
            ;;
    esac
}

XTS_DEX_ENTRY=$(resolve_dex_entry "$XTS_SMALI_FILE")
SCREEN_STATUS_DEX_ENTRY=$(resolve_dex_entry "$SCREEN_STATUS_SMALI_FILE")

PATCH_OUTCOME=$(
    python3 -B - \
        "$APK_PATH" \
        "$XTS_SMALI_FILE" \
        "$XTS_DEX_ENTRY" \
        "$SCREEN_STATUS_SMALI_FILE" \
        "$SCREEN_STATUS_DEX_ENTRY" <<'PY'
import re
import sys
import zipfile
from pathlib import Path


class PatchError(Exception):
    pass


apk_path = Path(sys.argv[1])
xts_path = Path(sys.argv[2])
xts_dex = sys.argv[3]
screen_path = Path(sys.argv[4])
screen_dex = sys.argv[5]

dex_entries = [xts_dex]
if screen_dex != xts_dex:
    dex_entries.append(screen_dex)

try:
    with zipfile.ZipFile(apk_path) as archive:
        names = [info.filename for info in archive.infolist()]
        if len(names) != len(set(names)):
            raise ValueError("ZIP contains duplicate member names")
        for entry in dex_entries:
            if names.count(entry) != 1:
                raise PatchError(f"原 APK 中 {entry} 数量异常")
except (OSError, EOFError, IndexError, MemoryError, OverflowError, RuntimeError,
        ValueError, zipfile.BadZipFile, zipfile.LargeZipFile, PatchError) as error:
    print(f"[!] 无法读取 APK 归档：{error}", file=sys.stderr)
    raise SystemExit(1)

spec_groups = {
    "xts": {
        "ver": {
            "descriptor": "onInitVerInfo(Lcom/xiaomi/modem/OemHookAgent;)V",
            "markers": (
                "->getModemHalChipId(Lcom/xiaomi/modem/OemHookAgent;)I",
                "->getModemChipId(Lcom/xiaomi/modem/OemHookAgent;)I",
                "->getBuildProfile(Lcom/xiaomi/modem/OemHookAgent;)Ljava/lang/String;",
                "->getManufacturerId(Lcom/xiaomi/modem/OemHookAgent;)I",
                "->getOemProductFlag(Lcom/xiaomi/modem/OemHookAgent;)I",
                "->isHalDecoupled(Lcom/xiaomi/modem/OemHookAgent;)Z",
            ),
            "payload": ("return-void",),
            "patched_patterns": (r"return-void",),
        },
        "xts": {
            "descriptor": "isXtsSupported()Z",
            "markers": (
                '"isXtsSupported"',
                "Lcom/android/phone/XtsApp;->mIsHalDecoupled:Z",
                "Lcom/android/phone/XtsApp;->mManufacturerId:I",
                "Lcom/android/phone/XtsApp;->mHalChipId:I",
                "Lcom/android/phone/XtsApp;->mOemProjectFlag:I",
            ),
            "payload": ("const/4 v0, 0x0", "return v0"),
            "patched_patterns": (
                r"const/4\s+v0,\s+0x0",
                r"return\s+v0",
            ),
        },
    },
    "screen_status": {
        "screen_status": {
            "descriptor": "onHookNotifyScreenStatusSync(I)Ljava/nio/ByteBuffer;",
            "markers": (
                "->onHookPkNotifyScreenStatus(I)[B",
                "->onHookSendSync([BI)Ljava/nio/ByteBuffer;",
            ),
            "payload": ("const/4 v0, 0x0", "return-object v0"),
            "patched_patterns": (
                r"const/4\s+v0,\s+0x0",
                r"return-object\s+v0",
            ),
        },
    },
}


def normalize_instruction(line):
    line = line.split("#", 1)[0].strip()
    if not line or line.startswith(".") or line.startswith(":"):
        return None
    return line


def find_sections(lines, specs):
    sections = {}
    for key, spec in specs.items():
        pattern = re.compile(
            r"^\s*\.method\s+.*" + re.escape(spec["descriptor"]) + r"\s*$"
        )
        matches = []
        for start, line in enumerate(lines):
            if not pattern.match(line.rstrip("\r\n")):
                continue
            for end in range(start + 1, len(lines)):
                if re.match(r"^\s*\.end method\s*$", lines[end].rstrip("\r\n")):
                    matches.append((start, end))
                    break
            else:
                raise PatchError(f"{spec['descriptor']} 缺少 .end method")
        if len(matches) != 1:
            raise PatchError(
                f"{spec['descriptor']} 数量异常：期望 1 个，实际 {len(matches)} 个"
            )
        sections[key] = matches[0]
    return sections


def inspect(lines, sections, specs):
    states = {}
    for key, spec in specs.items():
        start, end = sections[key]
        block = "".join(lines[start : end + 1])
        instructions = []
        for line in lines[start + 1 : end]:
            instruction = normalize_instruction(line)
            if instruction is not None:
                instructions.append(instruction)
        patterns = spec["patched_patterns"]
        patched = bool(
            len(instructions) >= len(patterns)
            and all(
                re.fullmatch(pattern, instructions[index])
                for index, pattern in enumerate(patterns)
            )
        )
        if not patched:
            missing = [marker for marker in spec["markers"] if marker not in block]
            if missing:
                raise PatchError(
                    f"{spec['descriptor']} 原始结构不符合预期，缺失标记：{', '.join(missing)}"
                )
        states[key] = patched
    return states


def patch_file(path, specs):
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    sections = find_sections(lines, specs)
    states = inspect(lines, sections, specs)
    if all(states.values()):
        return False
    changed = 0
    for key in sorted(sections, key=lambda item: sections[item][0], reverse=True):
        if states[key]:
            continue
        start, end = sections[key]
        register_lines = [
            index
            for index in range(start + 1, end)
            if re.match(r"^\s*\.(?:locals|registers)\s+\d+\s*$", lines[index].rstrip("\r\n"))
        ]
        if len(register_lines) != 1:
            raise PatchError(
                f"{specs[key]['descriptor']} 的寄存器声明数量异常：期望 1 个，实际 {len(register_lines)} 个"
            )
        register_index = register_lines[0]
        register_line = lines[register_index]
        newline = "\r\n" if register_line.endswith("\r\n") else "\n"
        indent = re.match(r"^(\s*)", register_line).group(1)
        payload = []
        for instruction in specs[key]["payload"]:
            payload.append(indent + instruction + newline)
            payload.append(newline)
        lines[register_index + 1 : register_index + 1] = payload
        changed += 1
    path.write_text("".join(lines), encoding="utf-8")
    verify_lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    verify_sections = find_sections(verify_lines, specs)
    verify_states = inspect(verify_lines, verify_sections, specs)
    if not all(verify_states.values()) or changed <= 0:
        raise PatchError("写入后的目标方法校验失败")
    return True


try:
    # Validate both files completely before writing either file.
    xts_lines = xts_path.read_text(encoding="utf-8").splitlines(keepends=True)
    xts_states = inspect(xts_lines, find_sections(xts_lines, spec_groups["xts"]), spec_groups["xts"])
    screen_lines = screen_path.read_text(encoding="utf-8").splitlines(keepends=True)
    screen_states = inspect(
        screen_lines,
        find_sections(screen_lines, spec_groups["screen_status"]),
        spec_groups["screen_status"],
    )
    if all(xts_states.values()) and all(screen_states.values()):
        print("SKIP")
        raise SystemExit(0)

    changed_dex = []
    if patch_file(xts_path, spec_groups["xts"]):
        changed_dex.append(xts_dex)
    if patch_file(screen_path, spec_groups["screen_status"]):
        if screen_dex not in changed_dex:
            changed_dex.append(screen_dex)
    if not changed_dex:
        raise PatchError("修改后的 Smali 未产生预期 DEX 变更")
    print("PATCHED " + ",".join(changed_dex))
except (OSError, PatchError) as error:
    print(f"[!] {error}", file=sys.stderr)
    raise SystemExit(1)
PY
) || fail "XtsApp / MiRilHook Smali 处理失败"
PATCH_OUTCOME="${PATCH_OUTCOME%$'\r'}"

if [[ "$PATCH_OUTCOME" == SKIP ]]; then
    "$APK_PATCHER_ZIPALIGN_COMMAND" -c -P 16 4 "$APK_PATH" >/dev/null 2>&1 ||
        fail "三个目标方法已补丁，但 APK 未对齐，拒绝静默改写"
    log "SKIP：XTS 查询、支持判断与屏幕状态 OEM Hook 均已补丁，APK 对齐正常"
    exit 0
fi

read -r PATCH_TAG CHANGED_DEX_CSV <<< "$PATCH_OUTCOME"
[[ "$PATCH_TAG" == PATCHED && -n "$CHANGED_DEX_CSV" ]] ||
    fail "Smali 修补返回状态异常：$PATCH_OUTCOME"

log "修改 XtsApp 与 MiRilHook 的三个目标方法（目标 DEX：$CHANGED_DEX_CSV）"
IFS=',' read -r -a CHANGED_DEX_ENTRIES <<< "$CHANGED_DEX_CSV"
for entry in "${CHANGED_DEX_ENTRIES[@]}"; do
    apk_patcher_record_entry "$entry" || fail "无法登记目标 DEX：$entry"
done

log "按单 DEX 快速路径回编译并校验 TeleService.apk"
apk_patcher_finalize || fail "TeleService.apk 回编译与校验失败"

python3 "$APK_PATCHER_SIGNING_TOOL" extract "$APK_PATH" "$SIGNING_BLOCK_AFTER" >/dev/null
cmp -s "$SIGNING_BLOCK_BEFORE" "$SIGNING_BLOCK_AFTER" ||
    fail "更新后 APK Signing Block 内容发生变化"
"$APK_PATCHER_ZIPALIGN_COMMAND" -c -P 16 4 "$APK_PATH" ||
    fail "更新后的 APK 未通过 zipalign 校验"

log "APPLY：补丁完成：$APK_PATH"
log "已原样保留 Signing Block 与 META-INF 证书材料，但 DEX 修改后 v1/v2/v3 内容完整性签名必然失效"
log "本产物仅适用于已确认系统扫描绕过完整性校验、仍需保留原证书身份的 ROM；不能作为普通 APK 安装"
