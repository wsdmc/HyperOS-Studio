#!/bin/bash
set -euo pipefail

patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
init_port_env "${1:-}"

std_print "阻止 HyperOS audio policy 向 Oplus HAL 下发 appname 遥测参数"
std_print "仅 NOP 两个 system_ext ARM64 库内已确认的 8 个 setParameters 调用点"
std_print "同时屏蔽 ODM Spatializer 已确认参数错误的一条日志调用"
std_print

patcher="$patcher_dir/patch_audio_appname.py"
if [[ ! -f "$patcher" || -L "$patcher" ]]; then
	err_print "音频 appname 定点修补器不存在或不是普通文件：$patcher"
	exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
	err_print "缺少 python3，无法执行音频 appname 定点修补"
	exit 1
fi

# project_dir 由 init_port_env 设置。
# shellcheck disable=SC2154
odm_contexts="$(get_part_contexts_path odm)"
odm_fsconfig="$(get_part_fsconfig_path odm)"
system_ext_contexts="$(get_part_contexts_path system_ext)"
system_ext_fsconfig="$(get_part_fsconfig_path system_ext)"

PYTHONDONTWRITEBYTECODE=1 python3 -B - \
	"$patcher_dir" \
	"$project_dir" \
	"$odm_contexts" \
	"$odm_fsconfig" \
	"$system_ext_contexts" \
	"$system_ext_fsconfig" <<'PY'
import importlib.util
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile


def std_print(msg):
    print(f"> {msg}", flush=True)


def skip_print(msg):
    print(f"> SKIP: {msg}", flush=True)


def warn_print(msg):
    print(f"! WARN: {msg}", file=sys.stderr, flush=True)


def err_exit(msg):
    print(f"! {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def same_file(left, right):
    if not right.is_file() or right.is_symlink():
        return False
    if left.stat().st_size != right.stat().st_size:
        return False
    with left.open("rb") as a, right.open("rb") as b:
        while True:
            x = a.read(1024 * 1024)
            y = b.read(1024 * 1024)
            if x != y:
                return False
            if not x:
                return True


def replace_file_if_different(src, dst):
    if same_file(src, dst):
        return False
    info = dst.stat() if dst.exists() else src.stat()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.tmp.", dir=dst.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        os.chmod(tmp_path, stat.S_IMODE(info.st_mode))
        if hasattr(os, "chown"):
            try:
                os.chown(tmp_path, info.st_uid, info.st_gid)
            except PermissionError:
                pass
        os.replace(tmp_path, dst)
    finally:
        tmp_path.unlink(missing_ok=True)
    return True


def validate_context_entry(contexts_text, library_name):
    expected_path = f"/system_ext/lib64/{library_name}"
    expected_context = "u:object_r:system_lib_file:s0"
    matches = 0
    valid = 0
    for line in contexts_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if fields[0].replace("\\", "") == expected_path:
            matches += 1
            if len(fields) == 2 and fields[1] == expected_context:
                valid += 1
    return matches == 1 and valid == 1


def validate_fsconfig_entry(fsconfig_text, library_name):
    expected_path = f"system_ext/lib64/{library_name}"
    matches = 0
    valid = 0
    for line in fsconfig_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if fields[0] == expected_path:
            matches += 1
            if (
                (len(fields) == 4 or (len(fields) == 5 and re.fullmatch(r"capabilities=(?:0|0x0+)", fields[4])))
                and fields[1] == "0"
                and fields[2] == "0"
                and fields[3] in ("0644", "644")
            ):
                valid += 1
    return matches == 1 and valid == 1


patcher_dir = Path(sys.argv[1])
project_dir = Path(sys.argv[2])
odm_contexts = Path(sys.argv[3])
odm_fsconfig = Path(sys.argv[4])
system_ext_contexts = Path(sys.argv[5])
system_ext_fsconfig = Path(sys.argv[6])

audio_mod = load_module("patch_audio_appname", patcher_dir / "patch_audio_appname.py")

# 独立 ODM 目标先预检；不存在时只跳过本子步骤。
spatializer_patcher_path = patcher_dir / "patch_spatializer_log.py"
spatializer_target = project_dir / "odm/lib64/soundfx/libOplusSpatializerAidl_DKY.so"
spatializer_initial = ""
spatializer_mod = None
spatializer_data = None
spatializer_report = None

if spatializer_target.is_symlink() or (spatializer_target.exists() and not spatializer_target.is_file()):
    err_exit(f"ODM Spatializer 目标不是普通文件：{spatializer_target}")
elif not spatializer_target.exists():
    warn_print("ODM Spatializer 库不存在，跳过坏日志子步骤")
else:
    if spatializer_patcher_path.is_symlink() or not spatializer_patcher_path.is_file():
        err_exit(f"Spatializer 修补器不是普通文件：{spatializer_patcher_path}")
    spatializer_mod = load_module("patch_spatializer_log", spatializer_patcher_path)
    try:
        safe_target = spatializer_mod.safe_path(spatializer_target, existing=True)
        spatializer_mod.validate_metadata(odm_contexts, odm_fsconfig)
        spatializer_data = safe_target.read_bytes()
        spatializer_report = spatializer_mod.inspect(spatializer_data)
        spatializer_initial = spatializer_report["state"]
    except (OSError, ValueError) as exc:
        print(f"Spatializer log patch rejected: {exc}", file=sys.stderr)
        err_exit("ODM Spatializer 日志调用或 metadata 结构不受支持")

library_names = (
    "libaudiopolicymanagerimpl.so",
    "libmiaudiopolicymanager.so",
)
target_files = {
    name: project_dir / "system_ext/lib64" / name for name in library_names
}
active_libraries = []
for library_name in library_names:
    target_file = target_files[library_name]
    if target_file.is_symlink():
        err_exit(f"不支持修改符号链接音频库：{target_file}")
    elif not target_file.exists():
        warn_print(f"待修补的音频库不存在，跳过：{target_file.relative_to(project_dir).as_posix()}")
        continue
    elif not target_file.is_file():
        err_exit(f"待修补的音频库不是普通文件：{target_file}")
    active_libraries.append(library_name)

if not active_libraries and not spatializer_initial:
    skip_print("没有可修补的 ARM64 音频库")
    std_print("处理完成")
    raise SystemExit(0)

initial_states = {}
if active_libraries:
    for metadata_file in (system_ext_contexts, system_ext_fsconfig):
        if metadata_file.is_symlink():
            err_exit(f"system_ext metadata 不能是符号链接：{metadata_file}")
        if not metadata_file.is_file():
            err_exit(f"文件不存在：{metadata_file}")
    contexts_text = system_ext_contexts.read_text(encoding="utf-8", errors="surrogateescape")
    fsconfig_text = system_ext_fsconfig.read_text(encoding="utf-8", errors="surrogateescape")

    # 在创建临时产物和写回工作树前，先完成两个目标的 metadata、ELF 与语义锚点全量预检。
    for library_name in active_libraries:
        if not validate_context_entry(contexts_text, library_name):
            err_exit(f"system_ext contexts 缺少唯一且正确的音频库条目：/system_ext/lib64/{library_name}")
        if not validate_fsconfig_entry(fsconfig_text, library_name):
            err_exit(f"system_ext fsconfig 缺少唯一的 0 0 0644 音频库条目：system_ext/lib64/{library_name}")
        target_file = target_files[library_name]
        try:
            initial_states[library_name] = audio_mod.inspect_file(
                target_file, audio_mod.LIBRARIES[library_name]
            ).state
        except (OSError, audio_mod.PatchError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            err_exit(f"音频库 ELF、语义锚点或调用点状态不受支持：{target_file.relative_to(project_dir).as_posix()}")

with tempfile.TemporaryDirectory(prefix="fix-audio-appname.apply.") as tmp_name:
    staging_dir = Path(tmp_name)
    staged_files = {}
    for library_name in active_libraries:
        target_file = target_files[library_name]
        staged_file = staging_dir / library_name
        shutil.copy2(target_file, staged_file)
        spec = audio_mod.LIBRARIES[library_name]
        try:
            audio_mod.patch_file(staged_file, spec)
            if audio_mod.inspect_file(staged_file, spec).state != "patched":
                err_exit(f"暂存音频库校验未达到 patched 状态：{library_name}")
        except (OSError, audio_mod.PatchError) as exc:
            err_exit(f"修补音频库失败：{library_name}：{exc}")
        staged_files[library_name] = staged_file

    spatializer_staged = None
    if spatializer_initial:
        spatializer_staged = staging_dir / "libOplusSpatializerAidl_DKY.so"
        shutil.copy2(spatializer_target, spatializer_staged)
        if spatializer_initial != "patched":
            updated = bytearray(spatializer_data)
            offset = spatializer_report["file_offset"]
            updated[offset : offset + 4] = spatializer_mod.NOP
            updated_bytes = bytes(updated)
            if spatializer_mod.inspect(updated_bytes)["state"] != "patched":
                err_exit("Spatializer 暂存修补校验失败")
            if (
                spatializer_data[:offset] != updated_bytes[:offset]
                or spatializer_data[offset + 4 :] != updated_bytes[offset + 4 :]
            ):
                err_exit("Spatializer 暂存产物出现非预期字节变化")
            spatializer_staged.write_bytes(updated_bytes)
            shutil.copystat(spatializer_target, spatializer_staged)
        if spatializer_mod.inspect(spatializer_staged.read_bytes())["state"] != "patched":
            err_exit("Spatializer 暂存校验未达到 patched 状态")

    for library_name in active_libraries:
        target_file = target_files[library_name]
        replace_file_if_different(staged_files[library_name], target_file)
        if audio_mod.inspect_file(target_file, audio_mod.LIBRARIES[library_name]).state != "patched":
            err_exit(f"写回后音频库状态异常：{target_file}")
        rel = target_file.relative_to(project_dir).as_posix()
        if initial_states[library_name] == "patched":
            skip_print(f"已是目标状态：{rel}")
        else:
            std_print(f"✅ 已定点修补：{rel}")

    if spatializer_initial:
        replace_file_if_different(spatializer_staged, spatializer_target)
        if spatializer_mod.inspect(spatializer_target.read_bytes())["state"] != "patched":
            err_exit(f"写回后 ODM Spatializer 状态异常：{spatializer_target}")
        if spatializer_initial == "patched":
            skip_print("ODM Spatializer 坏日志已屏蔽")
        else:
            std_print("✅ 已屏蔽 ODM Spatializer 单条坏日志（4 字节）")

std_print("未修改 32 位库、路由/音量控制与 SELinux 策略")
std_print("处理完成")
PY
