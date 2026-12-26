#!/usr/bin/env python3
"""Static contract tests for the OnePlus 15 reserve block-device contexts."""

import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


MODULE = Path(__file__).resolve().parent
CONTEXTS = MODULE / "config/oplusreserve_file_contexts"
APPLY = MODULE / "apply.sh"
POLICY = MODULE / "config/selinux_policy.cil.in"
BUNDLE = MODULE / "config/selinux_bundle.tsv"
OP15 = MODULE.parents[1] / "OP15_port.sh"
MERGER_PATH = MODULE.parents[1] / "tools/selinux_merge/selinux_merge.py"
SPEC = importlib.util.spec_from_file_location("oplus_avc_contract_merger", MERGER_PATH)
assert SPEC and SPEC.loader
MERGER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MERGER
SPEC.loader.exec_module(MERGER)


def test_contexts() -> None:
    entries = CONTEXTS.read_text(encoding="utf-8").splitlines()
    assert entries == [
        "/dev/block/sdf2 u:object_r:oppo_block_device:s0",
    ]


def test_script_contract() -> None:
    text = APPLY.read_text(encoding="utf-8")
    assert 'merge_contexts_file "$contexts_patch" "$destination_file"' in text
    assert "oppo_block_device" in text
    assert "/dev/block/sdf2" in text
    assert "/dev/block/by-name/oplusreserve1" not in text
    assert "setenforce" not in text
    assert "secinfo" not in text


def test_ueventd_create_policy_contract() -> None:
    assert BUNDLE.read_text(encoding="utf-8").splitlines() == [
        "# 类型\t目标\t相对 fix_oplus_avc 目录的片段或项目内必需文件",
        "require\tproject\tvendor/etc/selinux/vendor_sepolicy.cil",
        "require\tproject\tvendor/etc/selinux/plat_pub_versioned.cil",
        "require\tproject\tsystem_ext/etc/selinux/system_ext_sepolicy.cil",
        "policy\tvendor_policy\tconfig/selinux_policy.cil.in",
    ]
    statements = [
        line.strip()
        for line in POLICY.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("(")
    ]
    assert statements == [
        "(allow ueventd oppo_block_device (blk_file (create getattr setattr)))",
        "(allow oppo_block_device tmpfs (filesystem (associate)))",
        "(allow mdm_feature oppo_block_device (blk_file (open read write)))",
        "(allow hal_charger_oplus oppo_block_device (blk_file (open read)))",
        "(allow oplus_hal_engineer_default oppo_block_device (blk_file (open read)))",
        "(allow oplus_hal_engineer_default oppo_reserve_file (dir (search)))",
        "(allow hal_oplus_sensor_aidl_default oppo_block_device (blk_file (open read)))",
        "(allow hal_oplus_misc_aidl_default oppo_block_device (blk_file (open read)))",
        "(allow hal_vibrator_default oppo_block_device (blk_file (open read)))",
        "(allow subsystem_daemon oppo_block_device (blk_file (open read)))",
        "(allow hal_gameopt_oplus_aidl domain (dir (search)))",
        "(allow hal_gameopt_oplus_aidl domain (file (read)))",
        "(allow hal_gameopt_oplus_aidl domain (file (open)))",
        "(allow hal_gameopt_oplus_aidl domain (file (getattr)))",
        "(allow init oppo_reserve_file (dir (relabelfrom)))",
        "(allow vendor_init oppo_reserve_file (dir (read relabelfrom)))",
        "(allow vendor_init oppo_reserve_file (file (getattr)))",
        "(allow vendor_init oppo_reserve_file (file (relabelfrom)))",
        "(allow vendor_init oppo_reserve_system_file (dir (search getattr setattr)))",
        "(allow vendor_init oppo_reserve_media_file (dir (search getattr setattr)))",
        "(allow vendor_init oppo_reserve_system_config (dir (getattr setattr)))",
        "(allow vendor_init oppo_reserve_media_log (dir (search getattr setattr)))",
        "(allow vendor_init oppo_reserve_system_file (dir (read relabelfrom)))",
        "(allow vendor_init oppo_reserve_media_file (dir (read relabelfrom)))",
        "(allow vendor_init oppo_reserve_system_config (dir (read relabelfrom)))",
        "(allow vendor_init oppo_reserve_media_log (dir (read relabelfrom)))",
        "(allow vendor_init oppo_reserve_system_config (file (getattr)))",
        "(allow vendor_init oppo_reserve_media_log (file (getattr)))",
        "(allow vendor_init oppo_reserve_system_config (file (relabelfrom)))",
        "(allow vendor_init oppo_reserve_media_log (file (relabelfrom)))",
        "(allow qsguard kmsg_device (chr_file (write)))",
        "(allow wlchg kmsg_device (chr_file (write)))",
        "(allow wlchg kmsg_device (chr_file (open)))",
        "(allow hal_urcc_default vendor_latency_device (chr_file (open)))",
        "(allow hal_charger_oplus oppo_block_device (blk_file (write)))",
        "(allow servicemanager vendor_hal_sensorscalibrate_qti_default (binder (call)))",
        "(allow cameramind_app vendor_hal_perf_default (binder (call)))",
        "(allow cameramind_app zygote (unix_stream_socket (getopt)))",
        "(allow vendor_wlc_app zygote (unix_stream_socket (getopt)))",
        "(allow vendor_timeservice_app zygote (unix_stream_socket (getopt)))",
        "(allow hal_graphics_composer_default vendor_smmu_proxy_device (chr_file (ioctl)))",
        "(allowx hal_graphics_composer_default vendor_smmu_proxy_device (ioctl chr_file (0x5500)))",
        "(allow system_app_${API_VERSION} hal_bluetooth_default (binder (call)))",
        "(allow system_app_${API_VERSION} hal_bootctl_default (binder (call)))",
        "(allow system_app_${API_VERSION} hal_contexthub_default (binder (call)))",
        "(allow system_app_${API_VERSION} vendor_hal_gatekeeper_qti (binder (call)))",
        "(allow system_app_${API_VERSION} vendor_hal_gnss_qti (binder (call)))",
        "(allow shell_${API_VERSION} vendor_hal_perf_default (binder (call)))",
        "(allow permissioncontroller_app zygote (unix_stream_socket (getopt)))",
        "(allow updater zygote (unix_stream_socket (getopt)))",
        "(allow traceur_app zygote (unix_stream_socket (getopt)))",
        "(allow priv_app zygote (unix_stream_socket (getopt)))",
        "(allow mediaprovider zygote (unix_stream_socket (getopt)))",
        "(allow shell_${API_VERSION} zygote (unix_stream_socket (getopt)))",
        "(allow untrusted_app_34 zygote (unix_stream_socket (getopt)))",
        "(allow untrusted_app_30 zygote (unix_stream_socket (getopt)))",
        "(allow vendor_init_${API_VERSION} radio_prop (property_service (set)))",
        "(allow vendor_qti_init_shell vendor_bluetooth_prop (property_service (set)))",
        "(allow vendor_qti_init_shell vendor_oplus_prop (property_service (set)))",
        "(allow mdm_feature vendor_oplus_prop (property_service (set)))",
        "(allow vendor_init_${API_VERSION} config_prop (property_service (set)))",
        "(allow platform_app system_prop (property_service (set)))",
        "(allow platform_app_36 system_prop (property_service (set)))",
    ]
    assert statements[0].endswith("(blk_file (create getattr setattr)))")
    policy = POLICY.read_text(encoding="utf-8")
    for forbidden in ("permissive", "dontaudit", "allow domain", "rild"):
        assert forbidden not in policy
    assert "filesystem (associate)" in policy
    assert "(allow mdm_feature oppo_block_device (blk_file (open read write)))" in policy
    assert "(allow hal_gameopt_oplus_aidl domain (dir (search)))" in policy
    assert "(allow hal_gameopt_oplus_aidl domain (file (read)))" in policy
    assert "(allow hal_gameopt_oplus_aidl domain (file (open)))" in policy
    assert "(allow hal_gameopt_oplus_aidl domain (file (getattr)))" in policy
    assert "(allow qsguard kmsg_device (chr_file (write)))" in policy
    assert "(allow servicemanager vendor_hal_sensorscalibrate_qti_default (binder (call)))" in policy
    assert "(allow cameramind_app vendor_hal_perf_default (binder (call)))" in policy
    assert "(allow system_app_${API_VERSION} hal_bluetooth_default (binder (call)))" in policy
    assert "(allow permissioncontroller_app zygote (unix_stream_socket (getopt)))" in policy
    assert "(allow untrusted_app_34 zygote (unix_stream_socket (getopt)))" in policy
    assert "(allow vendor_qti_init_shell vendor_bluetooth_prop (property_service (set)))" in policy
    assert "(allow hal_graphics_composer_default vendor_smmu_proxy_device (chr_file (ioctl)))" in policy
    assert "(allowx hal_graphics_composer_default vendor_smmu_proxy_device (ioctl chr_file (0x5500)))" in policy
    apply_source = APPLY.read_text(encoding="utf-8")
    assert 'load_selinux_bundle_manifest "$selinux_bundle_manifest" "$patcher_dir"' in apply_source
    assert 'check_selinux_bundle_requirements "$project_dir"' in apply_source
    assert "required_policy_types" in apply_source
    assert "    ueventd\n" in apply_source
    assert "    oppo_block_device\n" in apply_source
    assert "typeattribute domain" in apply_source
    assert "system_ext_sepolicy.cil" in apply_source


def test_versioned_rules_follow_current_vendor_api() -> None:
    template = POLICY.read_text(encoding="utf-8")
    versioned_rules = [line for line in template.splitlines() if "${API_VERSION}" in line]
    assert len(versioned_rules) == 9
    assert [sum(domain + "_${API_VERSION}" in line for line in versioned_rules)
            for domain in ("system_app", "shell", "vendor_init")] == [5, 2, 2]
    for api in ("202404", "202504"):
        expanded = MERGER.expand_fragment_template(template, api)
        assert "${" not in expanded
        for domain in ("system_app", "shell", "vendor_init"):
            assert domain + "_" + api in expanded
            other = "202504" if api == "202404" else "202404"
            assert domain + "_" + other not in expanded
        merged, _, _, _ = MERGER.merge_policy_fragments("", [template], api)
        rules = [MERGER.normalize_cil(line) for line in expanded.splitlines()
                 if line.strip().startswith("(")]
        normalized = MERGER.normalize_cil(merged)
        for rule in rules:
            assert rule in normalized
        assert MERGER.merge_policy_fragments(merged, [template], api)[0] == merged


def test_current_vendor_attributes_are_required() -> None:
    text = APPLY.read_text(encoding="utf-8")
    assert 'api_version="$(tr -d' in text
    assert 'required_versioned_domains=(system_app shell vendor_init)' in text
    start = text.index("required_versioned_domains=(")
    end = text.index("required_policy_types=(", start)
    validation = text[start:end]
    assert '"$vendor_versioned_policy"' in validation
    if sys.platform == "win32":
        git = shutil.which("git")
        assert git, "Git Bash is required for the shell contract test on Windows"
        bash = Path(git).resolve().parents[1] / "bin/bash.exe"
    else:
        bash_command = shutil.which("bash")
        assert bash_command, "Bash is required for the shell contract test"
        bash = Path(bash_command)
    assert bash.is_file(), "A native Bash executable is required"
    with tempfile.TemporaryDirectory(prefix="oplus-avc-api-contract-") as directory:
        policy = Path(directory) / "plat_pub_versioned.cil"
        script = ('set -euo pipefail\napi_version="$1"\nvendor_versioned_policy="$2"\n'
                  'err_print() { printf "%s\\n" "$*" >&2; }\n' + validation)
        for api in ("202404", "202504"):
            declarations = [f"(typeattribute {domain}_{api})\n"
                            for domain in ("system_app", "shell", "vendor_init")]
            policy.write_text("".join(declarations), encoding="utf-8", newline="\n")
            result = subprocess.run([str(bash), "-c", script, "oplus-api-test", api,
                                     policy.as_posix()], capture_output=True, text=True, encoding="utf-8")
            assert result.returncode == 0, result.stderr
            for missing in declarations:
                policy.write_text("".join(line for line in declarations if line != missing),
                                  encoding="utf-8", newline="\n")
                result = subprocess.run([str(bash), "-c", script, "oplus-api-test", api,
                                         policy.as_posix()], capture_output=True, text=True, encoding="utf-8")
                assert result.returncode == 1
                assert missing.split()[1].rstrip(")") in result.stderr
            other = "202504" if api == "202404" else "202404"
            policy.write_text("".join(declarations), encoding="utf-8", newline="\n")
            result = subprocess.run([str(bash), "-c", script, "oplus-api-test", other,
                                     policy.as_posix()], capture_output=True, text=True, encoding="utf-8")
            assert result.returncode == 1


def test_op15_order() -> None:
    text = OP15.read_text(encoding="utf-8")
    ltpo = text.index("features/fix_oplus_ltpo")
    oplus_avc = text.index("common/fix_oplus_avc")
    coloros_display = text.index("common/coloros_display")
    vendor_avc = text.index("common/fix_vendor_avc")
    assert ltpo < oplus_avc
    assert oplus_avc < vendor_avc
    assert coloros_display < vendor_avc


if __name__ == "__main__":
    test_contexts()
    test_script_contract()
    test_ueventd_create_policy_contract()
    test_versioned_rules_follow_current_vendor_api()
    test_current_vendor_attributes_are_required()
    test_op15_order()
    print("Oplus AVC contract passed")
