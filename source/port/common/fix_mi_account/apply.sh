#!/bin/bash
set -euo pipefail

patcher_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
init_port_env "${1:-}"

account_source_root="${ACCOUNT_SOURCE_ROOT:?Set the prepared Xiaomi account source root}"
std_print "修复小米账号"
std_print
std_print "方案来自 DNA 群 @夜陌、皮神，本人仅负责插件整合"
std_print "从小米原包分区动态提取资源，不使用模块内二进制载荷"
std_print "mi_odm、mi_vendor 仅作为来源，最终目标保持 odm、vendor 真实分区名"
std_print

# shellcheck disable=SC2154 # port_dir 和 project_dir 由 init_port_env/tools.sh 导出。
odm_contexts="$(get_part_contexts_path odm)"
odm_fsconfig="$(get_part_fsconfig_path odm)"
vendor_contexts="$(get_part_contexts_path vendor)"
vendor_fsconfig="$(get_part_fsconfig_path vendor)"

PYTHONDONTWRITEBYTECODE=1 python3 -B - \
	"$port_dir" \
	"$project_dir" \
	"$patcher_dir" \
	"$account_source_root" \
	"$odm_contexts" \
	"$odm_fsconfig" \
	"$vendor_contexts" \
	"$vendor_fsconfig" <<'PY'
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile


def std_print(msg):
    print(f"> {msg}", flush=True)


def err_exit(msg):
    print(f"! {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


port_dir = Path(sys.argv[1])
project_dir = Path(sys.argv[2]).resolve(strict=True)
patcher_dir = Path(sys.argv[3]).resolve(strict=True)
account_source_root = Path(sys.argv[4])
target_metadata = {
    "odm": (Path(sys.argv[5]), Path(sys.argv[6])),
    "vendor": (Path(sys.argv[7]), Path(sys.argv[8])),
}

sys.path.insert(0, str(port_dir / "tools"))
import partition_metadata as pm
import runtime_file_contexts as rfc


def is_safe_relative(rel):
    if not rel or rel.startswith("/") or rel.endswith("/") or "\\" in rel:
        return False
    if any(ch.isspace() for ch in rel):
        return False
    parts = PurePosixPath(rel).parts
    if any(part in ("", ".", "..") for part in parts):
        return False
    return str(PurePosixPath(rel)) == rel


def check_regular(path, desc=None):
    if not path.is_file():
        err_exit(f"文件不存在：{desc or path}")


def load_manifest_rows(manifest_path):
    check_regular(manifest_path)
    rows = []
    seen = set()
    for raw in manifest_path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\r")
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 2 or not fields[0] or not fields[1]:
            err_exit(f"来源清单格式错误：{manifest_path}")
        op, rel = fields
        if op not in ("replace", "missing"):
            err_exit(f"来源清单操作无效：{op}")
        if not is_safe_relative(rel):
            err_exit(f"来源清单路径不安全：{rel}")
        if rel in seen:
            err_exit(f"来源清单存在重复路径：{rel}")
        seen.add(rel)
        rows.append((op, rel))
    if not rows:
        err_exit(f"来源清单为空：{manifest_path}")
    return rows, seen


def load_selinux_bundle(manifest_path, bundle_dir):
    if not bundle_dir.is_dir() or bundle_dir.is_symlink():
        err_exit(f"SELinux bundle 目录不存在或不是普通目录：{bundle_dir}")
    check_regular(manifest_path)
    if manifest_path.is_symlink():
        err_exit(f"SELinux bundle 清单不能是符号链接：{manifest_path}")
    if not manifest_path.resolve(strict=True).is_relative_to(bundle_dir):
        err_exit(f"SELinux bundle 清单不属于声明目录：{manifest_path}")
    requirements = []
    policy_count = 0
    context_count = 0
    seen = set()
    for raw in manifest_path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\r")
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 3 or any(not f for f in fields):
            err_exit(f"SELinux bundle 清单格式错误：{manifest_path}")
        rec_type, target_name, rel = fields
        if not is_safe_relative(rel):
            err_exit(f"SELinux bundle 相对路径不安全：{rel}")
        rec_key = f"{rec_type}:{target_name}:{rel}"
        if rec_key in seen:
            err_exit(f"SELinux bundle 清单条目重复：{rec_key}")
        seen.add(rec_key)
        if rec_type == "require":
            if target_name != "project":
                err_exit(f"SELinux bundle require 目标无效：{target_name}")
            requirements.append(rel)
        elif rec_type in ("policy", "policy_generator"):
            if target_name != "vendor_policy":
                err_exit(f"SELinux bundle policy 目标无效：{target_name}")
            frag = bundle_dir / rel
            check_regular(frag)
            if frag.is_symlink() or not frag.resolve(strict=True).is_relative_to(bundle_dir):
                err_exit(f"SELinux bundle 片段无效或越出声明目录：{frag}")
            policy_count += 1
        elif rec_type == "contexts":
            if not re.fullmatch(r"[a-z][a-z0-9_]*", target_name):
                err_exit(f"SELinux bundle contexts 目标无效：{target_name}")
            frag = bundle_dir / rel
            check_regular(frag)
            if frag.is_symlink() or not frag.resolve(strict=True).is_relative_to(bundle_dir):
                err_exit(f"SELinux bundle 片段无效或越出声明目录：{frag}")
            context_count += 1
        else:
            err_exit(f"SELinux bundle 清单类型无效：{rec_type}")
    if not requirements:
        err_exit(f"SELinux bundle 清单为空或缺少 require：{manifest_path}")
    if policy_count == 0 and context_count == 0:
        err_exit(f"SELinux bundle 没有 policy 或 contexts 交付物：{manifest_path}")
    return requirements


def validate_mtd_contract(odm_root):
    rc = odm_root / "etc/init/vendor.xiaomi.hardware.aidl.mtdservice-service.rc"
    check_regular(rc)
    if rc.is_symlink():
        err_exit("mtdservice rc 不能是符号链接")
    lines = set(rc.read_text(encoding="utf-8", errors="replace").splitlines())
    if (
        "service vendor.mtdservice /odm/bin/mtd" not in lines
        or "    mkdir /data/vendor/images 0770 system system" not in lines
    ):
        err_exit("正式版 mtdservice 入口或数据目录契约不匹配")


def validate_idmanager_contract(odm_root):
    rc = odm_root / "etc/init/vendor.xiaomi.hardware.idmanager_qcom.rc"
    manifest = odm_root / "etc/vintf/manifest/vendor.xiaomi.hardware.idmanager.xml"
    check_regular(rc)
    check_regular(manifest)
    if rc.is_symlink() or manifest.is_symlink():
        err_exit("idmanager rc/manifest 不能是符号链接")
    lines = set(rc.read_text(encoding="utf-8", errors="replace").splitlines())
    if "service vendor.idmanger /odm/bin/idmanager" not in lines:
        err_exit("idmanager rc 的服务入口与目标 contexts 不一致")
    for iface in (
        "    interface aidl vendor.xiaomi.hardware.idmanager.IIdManagerService/default",
        "    interface aidl vendor.xiaomi.hardware.idmanager.ISecidService/default",
    ):
        if iface not in lines:
            err_exit(f"idmanager rc 缺少 AIDL 接口：{iface}")


def same_file(src, dst):
    if dst.is_symlink() or not dst.is_file():
        return False
    if src.stat().st_size != dst.stat().st_size:
        return False
    with src.open("rb") as a, dst.open("rb") as b:
        while True:
            x = a.read(1024 * 1024)
            y = b.read(1024 * 1024)
            if x != y:
                return False
            if not x:
                return True


def replace_entry(src, dst):
    if src.is_symlink():
        link_target = os.readlink(src)
        if dst.is_symlink() and os.readlink(dst) == link_target:
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.tmp.", dir=dst.parent)
        os.close(fd)
        tmp_path = Path(tmp_name)
        tmp_path.unlink()
        try:
            os.symlink(link_target, tmp_path)
            os.replace(tmp_path, dst)
        finally:
            if tmp_path.is_symlink() or tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        return
    if same_file(src, dst):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.tmp.", dir=dst.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        if hasattr(os, "chown"):
            info = src.stat()
            try:
                os.chown(tmp_path, info.st_uid, info.st_gid)
            except PermissionError:
                pass
        os.replace(tmp_path, dst)
    finally:
        tmp_path.unlink(missing_ok=True)


def copy_missing_entry(src, dst):
    if dst.exists() or dst.is_symlink():
        if src.is_symlink():
            if not dst.is_symlink() or os.readlink(src) != os.readlink(dst):
                err_exit(f"最终目标已存在且符号链接不同：{dst}")
        elif not dst.is_file() or dst.is_symlink() or not same_file(src, dst):
            err_exit(f"最终目标已存在且内容不同：{dst}")
        return
    replace_entry(src, dst)


pairs = (
    ("mi_odm", "odm", patcher_dir / "config/mi_odm_sources.tsv"),
    ("mi_vendor", "vendor", patcher_dir / "config/mi_vendor_sources.tsv"),
)
exec_overrides_path = patcher_dir / "config/exec_context_overrides.tsv"
exec_policies = (
    project_dir / "vendor/etc/selinux/vendor_sepolicy.cil",
    project_dir / "vendor/etc/selinux/vendor_sepolicy_debug.cil",
)
selinux_bundle_path = patcher_dir / "config/selinux_bundle.tsv"

# 1. Preflight runtime contexts
runtime_contexts = {}
try:
    for part in ("odm", "vendor"):
        c_path, f_path = target_metadata[part]
        runtime_contexts[part] = rfc.prepare(project_dir, part, c_path, f_path, apply=False)
except (pm.MetadataError, OSError, ValueError) as exc:
    err_exit(f"runtime contexts 准备失败：{exc}")

check_regular(exec_overrides_path)
for p in exec_policies:
    check_regular(p)

# 2. Load manifests & SELinux bundle
manifest_rows = {}
manifest_sets = {}
for src_part, tgt_part, mf_path in pairs:
    rows, rel_set = load_manifest_rows(mf_path)
    manifest_rows[tgt_part] = rows
    manifest_sets[tgt_part] = rel_set

requirements = load_selinux_bundle(selinux_bundle_path, patcher_dir)

# Validate SELinux bundle sources
for req in requirements:
    if req.startswith("odm/"):
        src_part, tgt_part = "mi_odm", "odm"
    elif req.startswith("vendor/"):
        src_part, tgt_part = "mi_vendor", "vendor"
    else:
        err_exit(f"账号 SELinux bundle 必需文件不属于 odm/vendor：{req}")
    rel = req[len(tgt_part) + 1 :]
    src_file = account_source_root / src_part / rel
    check_regular(src_file)
    if src_file.is_symlink():
        err_exit(f"账号 SELinux bundle 来源不能是符号链接：{src_file}")
    if rel not in manifest_sets[tgt_part]:
        err_exit(f"账号 SELinux bundle 必需文件未列入来源清单：{req}")

validate_mtd_contract(account_source_root / "mi_odm")
validate_idmanager_contract(account_source_root / "mi_odm")

# 3. Validate exec_context_overrides
vendor_rt_contexts = runtime_contexts["vendor"]
check_regular(vendor_rt_contexts)
policy_ctx_values = set()
for line in vendor_rt_contexts.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
    fields = line.split()
    if len(fields) >= 2:
        policy_ctx_values.add(fields[1])

policy_texts = [p.read_text(encoding="utf-8", errors="replace") for p in exec_policies]
policy_line_sets = [set(t.splitlines()) for t in policy_texts]
override_lines = []
seen_overrides = set()
for raw in exec_overrides_path.read_text(encoding="utf-8").splitlines():
    line = raw.rstrip("\r")
    if not line or line.startswith("#"):
        continue
    fields = line.split("\t")
    if len(fields) != 2 or not fields[0] or not fields[1]:
        err_exit(f"执行上下文覆盖清单格式错误：{exec_overrides_path}")
    ctx_path, ctx_val = fields
    norm_path = ctx_path.replace("\\", "")
    if norm_path.startswith("/odm/"):
        tgt_part, src_part = "odm", "mi_odm"
    elif norm_path.startswith("/vendor/"):
        tgt_part, src_part = "vendor", "mi_vendor"
    else:
        err_exit(f"执行上下文覆盖路径不属于 odm/vendor：{ctx_path}")
    rel = norm_path[len(tgt_part) + 2 :]
    if not is_safe_relative(rel):
        err_exit(f"执行上下文覆盖路径不安全：{ctx_path}")
    if norm_path in seen_overrides:
        err_exit(f"执行上下文覆盖路径重复：{ctx_path}")
    seen_overrides.add(norm_path)
    if not re.fullmatch(r"u:object_r:[A-Za-z0-9_]+:s0", ctx_val):
        err_exit(f"执行上下文格式无效：{ctx_val}")
    if ctx_val not in policy_ctx_values:
        err_exit(f"目标策略未使用执行上下文：{ctx_val}")
    exec_type = ctx_val[len("u:object_r:") : -len(":s0")]
    if not exec_type.endswith("_exec"):
        err_exit(f"服务执行标签缺少 _exec 后缀：{ctx_val}")
    domain_type = exec_type[: -len("_exec")]
    trans_re = re.compile(rf"(?m)^\(typetransition init(?:_[0-9]+)? {re.escape(exec_type)} process {re.escape(domain_type)}\)$")
    for p, line_set, full_text in zip(exec_policies, policy_line_sets, policy_texts):
        if f"(type {exec_type})" not in line_set or f"(type {domain_type})" not in line_set or not trans_re.search(full_text):
            err_exit(f"目标策略缺少服务独立域或 init 转换：{domain_type} ({p})")
    check_regular(account_source_root / src_part / rel)
    if rel not in manifest_sets[tgt_part]:
        err_exit(f"执行上下文覆盖路径未列入来源清单：{rel}")
    override_lines.append(line)
if not override_lines:
    err_exit(f"执行上下文覆盖清单为空：{exec_overrides_path}")

# 4. Preflight all source manifests & translated metadata BEFORE any project write
translated_plans = {}
for src_part, tgt_part, mf_path in pairs:
    if not (project_dir / src_part).is_dir():
        err_exit(f"还未分解分区：{src_part}")
    if not (project_dir / tgt_part).is_dir():
        err_exit(f"还未分解分区：{tgt_part}")
    src_dir = account_source_root / src_part
    tgt_dir = project_dir / tgt_part
    if not src_dir.is_dir() or src_dir.is_symlink():
        err_exit(f"原包来源目录不存在或不是普通目录：{src_dir}")
    if not tgt_dir.is_dir() or tgt_dir.is_symlink():
        err_exit(f"最终目标分区不存在或不是普通目录：{tgt_dir}")
    src_real = src_dir.resolve(strict=True)
    tgt_real = tgt_dir.resolve(strict=True)
    if src_real == tgt_real:
        err_exit(f"原包来源目录不能同时作为最终目标分区：{src_dir}")
    try:
        pm.validate_partition_mapping(src_real.name, tgt_real.name)
    except pm.MetadataError as exc:
        err_exit(str(exc))
    src_ctx = account_source_root / "config" / f"{src_part}_file_contexts"
    src_fsc = account_source_root / "config" / f"{src_part}_fs_config"
    tgt_ctx, tgt_fsc = target_metadata[tgt_part]
    for f in (src_ctx, src_fsc, tgt_ctx, tgt_fsc):
        check_regular(f)
    for op, rel in manifest_rows[tgt_part]:
        src_p = src_dir / rel
        tgt_p = tgt_dir / rel
        if not src_p.parent.resolve().is_relative_to(src_real):
            err_exit(f"原包来源路径通过符号链接越出分区：{src_p}")
        if not tgt_p.parent.resolve().is_relative_to(tgt_real):
            err_exit(f"最终目标路径通过符号链接越出分区：{tgt_p}")
        if (not src_p.is_file() and not src_p.is_symlink()) or (src_p.is_dir() and not src_p.is_symlink()):
            err_exit(f"原包来源文件不存在或不是普通文件：{src_p}")
        if tgt_p.is_dir() and not tgt_p.is_symlink():
            err_exit(f"最终目标路径是目录，无法写入文件：{tgt_p}")
    try:
        rel_list = [rel for _, rel in manifest_rows[tgt_part]]
        tr_ctx = pm.translate_manifest(pm.read_lines(src_ctx), rel_list, "contexts", f"/{src_part}", f"/{tgt_part}")
        tr_fsc = pm.translate_manifest(pm.read_lines(src_fsc), rel_list, "fsconfig", src_part, tgt_part)
        translated_plans[tgt_part] = (tr_ctx, tr_fsc)
    except (pm.MetadataError, OSError) as exc:
        err_exit(f"分区元数据工具：{exc}")

# 5. Apply runtime contexts
try:
    for part in ("odm", "vendor"):
        c_path, f_path = target_metadata[part]
        runtime_contexts[part] = rfc.prepare(project_dir, part, c_path, f_path, apply=True)
except (pm.MetadataError, OSError, ValueError) as exc:
    err_exit(f"runtime contexts 准备失败：{exc}")

# 6. Copy files & merge partition/runtime metadata
for src_part, tgt_part, _ in pairs:
    std_print(f"开始处理：{src_part} → {tgt_part}")
    src_dir = account_source_root / src_part
    tgt_dir = project_dir / tgt_part
    for op, rel in manifest_rows[tgt_part]:
        src_p = src_dir / rel
        tgt_p = tgt_dir / rel
        if op == "replace":
            replace_entry(src_p, tgt_p)
        else:
            copy_missing_entry(src_p, tgt_p)
    tr_ctx, tr_fsc = translated_plans[tgt_part]
    tgt_ctx, tgt_fsc = target_metadata[tgt_part]
    rt_ctx = runtime_contexts[tgt_part]
    try:
        pm.write_lines(tgt_ctx, pm.merge_metadata(tr_ctx, pm.read_lines(tgt_ctx), "contexts"), "contexts", preserve_from=tgt_ctx)
        pm.write_lines(tgt_fsc, pm.merge_metadata(tr_fsc, pm.read_lines(tgt_fsc), "fsconfig"), "fsconfig", preserve_from=tgt_fsc)
        pm.write_lines(rt_ctx, pm.merge_metadata(tr_ctx, pm.read_lines(rt_ctx), "contexts"), "contexts", preserve_from=rt_ctx)
    except (pm.MetadataError, OSError) as exc:
        err_exit(f"分区元数据工具：{exc}")
    std_print(f"✅ {src_part} → {tgt_part} 文件、contexts 与 fsconfig 已合并")

# 7. Merge exec context overrides
try:
    for part in ("odm", "vendor"):
        tgt_ctx = target_metadata[part][0]
        pm.write_lines(
            tgt_ctx,
            pm.merge_metadata(override_lines, pm.read_lines(tgt_ctx), "contexts", patch_prefix=f"/{part}/"),
            "contexts",
            preserve_from=tgt_ctx,
        )
    for part in ("odm", "vendor"):
        rt_ctx = runtime_contexts[part]
        pm.write_lines(
            rt_ctx,
            pm.merge_metadata(override_lines, pm.read_lines(rt_ctx), "contexts"),
            "contexts",
            preserve_from=rt_ctx,
        )
except (pm.MetadataError, OSError) as exc:
    err_exit(f"分区元数据工具：{exc}")
std_print("✅ Xiaomi Fido、支付与 MiKeyBag 执行标签已恢复到原包独立域")

# 8. Post-install verification
present = 0
for req in requirements:
    tgt = project_dir / req
    if not tgt.parent.resolve().is_relative_to(project_dir):
        err_exit(f"SELinux bundle 必需路径通过符号链接越出项目：{tgt}")
    if tgt.exists() or tgt.is_symlink():
        present += 1
        if not tgt.is_file() or tgt.is_symlink():
            err_exit(f"SELinux bundle 必需文件类型无效：{tgt}")
if present != len(requirements):
    err_exit(f"账号 SELinux bundle 未形成完整的目标交付物（{present}/{len(requirements)}）")

validate_mtd_contract(project_dir / "odm")
validate_idmanager_contract(project_dir / "odm")
std_print("✅ 已整理 mtd 独立域策略与 contexts bundle，交由下游 common/fix_vendor_avc 统一合并")
std_print("处理完成")
PY
