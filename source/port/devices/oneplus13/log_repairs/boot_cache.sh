#!/usr/bin/env bash
# Source after the current port tools. All destructive work uses its interfaces.
ui_log_boot_artifact_cleanup() (
    set -euo pipefail
    local boot_phase=${1:?} boot_project=${2:?} boot_record=${3:?}
    local boot_helper boot_plan boot_paths boot_part boot_relative boot_jar
    local -a boot_jars boot_args
    boot_helper=$(_port_pwd_p "$(dirname -- "${BASH_SOURCE[0]}")")
    for boot_api in remove_path_if_exists remove_part_metadata_prefix init_port_env; do
        declare -F "$boot_api" >/dev/null || { printf 'Missing port API: %s\n' "$boot_api" >&2; exit 1; }
    done
    init_port_env "$boot_project"
    IFS=: read -r -a boot_jars <<< "${OP13_BOOT_CACHE_JARS:-/system/framework/framework.jar}"
    # shellcheck disable=SC2154 # Current tools.sh defines _port_root_dir.
    boot_args=(--port "$_port_root_dir" --project "$boot_project")
    for boot_jar in "${boot_jars[@]}"; do boot_args+=(--jar "$boot_jar"); done
    case "$boot_phase" in
        preflight)
            python3 -B "$boot_helper/boot_cache.py" "${boot_args[@]}"
            ;;
        cleanup)
            # The passed record belongs to the enclosing executor, outside protected trees.
            [[ -d "$boot_record" && ! -L "$boot_record" ]] || { printf 'Boot cleanup record directory missing/unsafe\n' >&2; exit 1; }
            boot_plan=$(mktemp "$boot_record/boot-cache-plan.XXXXXX.json")
            rm -f -- "$boot_plan"
            boot_paths=$(mktemp "${TMPDIR:-/tmp}/boot-cache-paths.XXXXXX")
            trap 'rm -f -- "$boot_paths"' EXIT
            # Python validates the entire family and both metadata files before the first remove.
            python3 -B "$boot_helper/boot_cache.py" "${boot_args[@]}" --output "$boot_plan" --emit > "$boot_paths"
            # Batch-remove validated paths in one Python process, preserving the exact
            # containment, non-symlink-parent, symlink-safe unlink, and logging contract
            # of remove_path_if_exists without thousands of per-file MSYS2 forks.
            python3 -B - "$project_dir" "$boot_paths" <<'PY'
import os
from pathlib import Path
import shutil
import stat
import sys

project_root = Path(os.path.realpath(sys.argv[1]))
paths_file = Path(sys.argv[2])

if not project_root.is_dir():
    print(f'! 项目目录不存在：{project_root}', file=sys.stderr)
    raise SystemExit(1)

verified_parents: dict[Path, Path] = {}


def verify_parent(parent: Path) -> Path:
    cached = verified_parents.get(parent)
    if cached is not None:
        return cached
    resolved = Path(os.path.realpath(parent))
    try:
        resolved.relative_to(project_root)
    except ValueError:
        print(f'! 拒绝通过项目外的符号链接父目录删除：{parent}', file=sys.stderr)
        raise SystemExit(1)
    cursor = project_root
    for part in parent.relative_to(project_root).parts:
        cursor = cursor / part
        try:
            info = os.lstat(cursor)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            print(f'! 拒绝通过符号链接父目录删除：{cursor}', file=sys.stderr)
            raise SystemExit(1)
        if not stat.S_ISDIR(info.st_mode):
            print(f'! 父路径不是目录：{cursor}', file=sys.stderr)
            raise SystemExit(1)
    verified_parents[parent] = resolved
    return resolved


for raw_line in paths_file.read_text(encoding='utf-8').splitlines():
    line = raw_line.rstrip('\r')
    fields = line.split('\t')
    if len(fields) != 2 or not fields[0] or not fields[1]:
        print('Invalid boot cleanup row', file=sys.stderr)
        raise SystemExit(1)
    boot_part, boot_relative = fields
    if '\\' in boot_part or '\\' in boot_relative:
        print(f'! 拒绝删除无效路径：{boot_part}/{boot_relative}', file=sys.stderr)
        raise SystemExit(1)
    requested = project_root / boot_part / boot_relative
    lexical = Path(os.path.normpath(os.path.abspath(requested)))
    try:
        rel_lexical = lexical.relative_to(project_root)
    except ValueError:
        print(f'! 拒绝删除项目目录之外的路径：{requested}', file=sys.stderr)
        raise SystemExit(1)
    if not rel_lexical.parts or lexical.name in ('.', '..'):
        print(f'! 拒绝删除无效路径：{requested}', file=sys.stderr)
        raise SystemExit(1)
    resolved_parent = verify_parent(lexical.parent)
    deletion_path = resolved_parent / lexical.name
    rel_posix = rel_lexical.as_posix()
    try:
        info = os.lstat(deletion_path)
    except FileNotFoundError:
        print(f'> SKIP: 路径不存在：{rel_posix}')
        continue
    if stat.S_ISLNK(info.st_mode):
        try:
            os.unlink(deletion_path)
        except PermissionError:
            try:
                os.chmod(deletion_path, 0o666)
                os.unlink(deletion_path)
            except OSError:
                os.rmdir(deletion_path)
    elif stat.S_ISDIR(info.st_mode):
        shutil.rmtree(deletion_path)
    else:
        try:
            os.unlink(deletion_path)
        except PermissionError:
            os.chmod(deletion_path, 0o666)
            os.unlink(deletion_path)
    print(f'> 已移除：{rel_posix}')
PY
            # Every original path deletion succeeded; now filter each metadata file once.
            python3 -B "$boot_helper/cache_batch_metadata.py" --port "$_port_root_dir" \
                --project "$boot_project" --plan "$boot_plan"
            printf 'Boot/server cache invalidation completed; plan: %s\n' "$boot_plan"
            ;;
        *) printf 'Unknown boot cache phase: %s\n' "$boot_phase" >&2; exit 2 ;;
    esac
)
