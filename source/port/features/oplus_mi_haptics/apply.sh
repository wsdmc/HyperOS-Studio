#!/bin/bash
set -euo pipefail
init_port_env "${1:-}"
patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
rtp="${OPLUS_MI_HAPTICS_RTP_DIR:?Set OPLUS_MI_HAPTICS_RTP_DIR to the approved source RTP directory}"
stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
# shellcheck disable=SC2154
python3 "$patcher_dir/stage.py" --project "$project_dir" --stage "$stage" --rtp "$rtp"
contexts="$(get_part_contexts_path odm)"
fsconfig="$(get_part_fsconfig_path odm)"
check_file_exists "$patcher_dir/prebuilt/odm/lib64/liboplus_mi_haptics.so"
check_file_exists "$contexts"
check_file_exists "$fsconfig"
load_selinux_bundle_manifest "$patcher_dir/config/selinux_bundle.tsv" "$patcher_dir"
std_print "接入一加原厂触感 HAL 的 Xiaomi 强度与 RTP 兼容"
replace_file_if_different "$patcher_dir/prebuilt/odm/lib64/liboplus_mi_haptics.so" "$project_dir/odm/lib64/liboplus_mi_haptics.so"
mkdir -p -- "$project_dir/odm/etc/vibrator/miui_rtp"
python3 - "$stage/manifest.json" "$project_dir/odm/etc/vibrator/miui_rtp" <<'PY'
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
dest_dir = Path(sys.argv[2])
dest_dir.mkdir(parents=True, exist_ok=True)

for raw_src in manifest["source_rtp"]:
    if not raw_src:
        continue
    src = Path(raw_src)
    if src.is_symlink() or not src.is_file():
        raise SystemExit(f"RTP source missing or invalid: {src}")
    dst = dest_dir / src.name
    if dst.is_dir() and not dst.is_symlink():
        raise SystemExit(f"Invalid RTP destination: {dst}")
    src_bytes = src.read_bytes()
    if not dst.is_symlink() and dst.is_file() and dst.stat().st_size == len(src_bytes) and dst.read_bytes() == src_bytes:
        continue
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.tmp.", dir=str(dest_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        st = src.stat()
        if hasattr(os, "chown"):
            try:
                os.chown(tmp_path, st.st_uid, st.st_gid)
            except PermissionError:
                pass
        os.chmod(tmp_path, st.st_mode & 0o7777)
        os.replace(tmp_path, dst)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
PY
rc_path="$(cat "$stage/rc.path")"
rc_path="${rc_path%$'\r'}"
rc_path="${rc_path//\\//}"
replace_file_if_different "$stage/vibrator.rc" "$rc_path"
merge_contexts_file "$stage/contexts" "$contexts"
merge_fsconfig_file "$stage/fsconfig" "$fsconfig"
merge_contexts_file "$stage/contexts" "$project_dir/odm/etc/selinux/odm_file_contexts"
std_print "触感 HAL 扩展已安装；原服务、马达配置与 linear 开关保留"
