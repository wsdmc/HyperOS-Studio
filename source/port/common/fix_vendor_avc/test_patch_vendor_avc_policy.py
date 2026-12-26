#!/usr/bin/env python3
"""Behavioural tests for the evidence-backed AVC policy patch."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("patch_vendor_avc_policy.py")
SPEC = importlib.util.spec_from_file_location("patch_vendor_avc_policy", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
MERGER_PATH = MODULE_PATH.parent.parent.parent / "tools" / "selinux_merge" / "selinux_merge.py"
MERGER_SPEC = importlib.util.spec_from_file_location("selinux_merge", MERGER_PATH)
assert MERGER_SPEC and MERGER_SPEC.loader
MERGER = importlib.util.module_from_spec(MERGER_SPEC)
sys.modules[MERGER_SPEC.name] = MERGER
MERGER_SPEC.loader.exec_module(MERGER)


API = "202504"
VENDOR = """
(type vendor_location)
(type occe_create)
(type vendor_hal_qspmhal_default)
(typeattribute vendor_hal_qspmhal_client)
(type vendor_hal_qspmhal_service)
(type hal_nfc_default)
(type hal_graphics_composer_default)
(type vendor_smmu_proxy_device)
(type vendor_hal_poweroptservice_qti)
(type engineer_vendor_daemon)
(type mdm_feature)
(type vendor_logdump_partition)
(type vendor_bsg_device)
(type vendor_display_prop)
(allow surfaceflinger_202504 vendor_display_prop (file (read getattr map open)))
(allow system_server_202504 vendor_display_prop (file (read getattr map open)))
(allow system_app_202504 vendor_display_prop (file (read getattr map open)))
"""
PLATFORM = "(type hal_allocator_default)\n(type system_suspend)\n"
VERSIONED = """(type tee_device_202504)
(type servicemanager_202504)
(type init)
(type vendor_init)
(type bootanim)
(type surfaceflinger)
(type oppo_reserve_file)
"""
SYSTEM_EXT = "(type qsguard_exec)\n"


def test_patch_is_complete_and_idempotent() -> None:
    patched = MODULE.patch_policy(VENDOR, PLATFORM, VERSIONED, API, SYSTEM_EXT)
    assert patched.count(MODULE.BEGIN_MARKER) == 1
    assert len(MODULE.render_rules(API)) == 16
    assert len(MODULE.render_attribute_extensions()) == 1
    assert len(MODULE.render_statements(API)) == 17
    for statement in MODULE.render_statements(API):
        assert patched.count(statement) == 1
    assert "(allow vendor_init vendor_logdump_partition (lnk_file (setattr)))" in patched
    assert (
        "(allow hal_graphics_composer_default vendor_smmu_proxy_device "
        "(chr_file (read open)))"
    ) in patched
    assert "(allow surfaceflinger vendor_hal_qspmhal_default (binder (call)))" in patched
    assert (
        "(typeattributeset vendor_hal_qspmhal_client "
        "(bootanim surfaceflinger occe_create))"
    ) in patched
    for forbidden_direct_allow in (
        "(allow bootanim vendor_hal_qspmhal_service (service_manager (find)))",
        "(allow surfaceflinger vendor_hal_qspmhal_service (service_manager (find)))",
        "(allow occe_create vendor_hal_qspmhal_service (service_manager (find)))",
    ):
        assert forbidden_direct_allow not in patched
    assert MODULE.patch_policy(patched, PLATFORM, VERSIONED, API, SYSTEM_EXT) == patched


def test_fragment_body_is_marker_free_for_unified_merge() -> None:
    fragment = MODULE.build_fragment_body(API)
    assert MODULE.BEGIN_MARKER not in fragment
    assert MODULE.END_MARKER not in fragment
    assert "${API_VERSION}" not in fragment
    for statement in MODULE.render_statements(API):
        assert fragment.count(statement) == 1


def test_unified_policy_accepts_extended_attribute_set() -> None:
    policy = (
        VENDOR
        + "\n"
        + "(typeattributeset vendor_hal_qspmhal_client "
        "(existing bootanim surfaceflinger occe_create))\n"
        + ";; BEGIN common/selinux_merge managed policy\n"
        + "\n".join(MODULE.render_rules(API))
        + "\n;; END common/selinux_merge managed policy\n"
    )
    assert MODULE.contains_typeattributeset_members(
        policy,
        "vendor_hal_qspmhal_client",
        ("bootanim", "surfaceflinger", "occe_create"),
    )


def test_context_generation_uses_the_merged_temporary_policy() -> None:
    old_rules = MODULE.render_rules(API)
    old_rules[8] = (
        "(allow hal_graphics_composer_default vendor_smmu_proxy_device "
        "(chr_file (read)))"
    )
    effective_policy = (
        VENDOR
        + "\n"
        + MODULE.UNIFIED_BEGIN_MARKER
        + "\n"
        + "\n".join([*old_rules, *MODULE.render_attribute_extensions()])
        + "\n"
        + MODULE.UNIFIED_END_MARKER
        + "\n"
    )
    merged_policy, _, _, _ = MERGER.merge_policy_fragments(
        effective_policy, [MODULE.build_fragment_body(API)], API
    )

    try:
        MODULE.patch_policy(effective_policy, PLATFORM, VERSIONED, API, SYSTEM_EXT)
    except MODULE.PolicyError as error:
        assert "vendor_smmu_proxy_device" in str(error)
    else:
        raise AssertionError("pre-merge policy was accepted for context generation")
    assert MODULE.patch_policy(merged_policy, PLATFORM, VERSIONED, API, SYSTEM_EXT) == merged_policy

    apply_source = MODULE_PATH.with_name("apply.sh").read_text(encoding="utf-8")
    context_generation = apply_source.split(
        'temporary_precompiled_service_contexts=""', 1
    )[1].split(
        "# ODM precompiled contexts are loaded early.", 1
    )[0]
    assert context_generation.count('--policy "${temporary_policy_files[0]}"') == 3
    assert '--policy "$effective_vendor_policy"' not in context_generation


def test_old_managed_fragment_is_upgraded() -> None:
    current_rules = MODULE.render_rules(API)
    current_statements = MODULE.render_statements(API)
    unsafe_qspm_revision = [
        *current_rules[:15],
        "(allow bootanim vendor_hal_qspmhal_service (service_manager (find)))",
        current_rules[15],
        "(allow surfaceflinger vendor_hal_qspmhal_service (service_manager (find)))",
        "(allow occe_create vendor_hal_qspmhal_service (service_manager (find)))",
    ]
    # Exercise every managed revision that may already be present in a target:
    # the original eight/fourteen-rule fragments and the interim nineteen-rule
    # QSPM revision that violated the target policy's client-only neverallow.
    for legacy_statements in (
        current_rules[:8],
        current_rules[:14],
        unsafe_qspm_revision,
    ):
        old_fragment = "\n".join(
            [
                MODULE.BEGIN_MARKER,
                *legacy_statements,
                MODULE.END_MARKER,
            ]
        )
        old = VENDOR + "\n" + old_fragment + "\n"
        upgraded = MODULE.patch_policy(old, PLATFORM, VERSIONED, API, SYSTEM_EXT)
        assert upgraded.count(MODULE.BEGIN_MARKER) == 1
        assert upgraded.count(MODULE.END_MARKER) == 1
        for statement in current_statements:
            assert upgraded.count(statement) == 1
        for direct_find in unsafe_qspm_revision:
            if "vendor_hal_qspmhal_service (service_manager (find))" in direct_find:
                assert direct_find not in upgraded


def test_unmanaged_duplicate_is_rejected() -> None:
    for statement in (
        MODULE.render_rules(API)[0],
        MODULE.render_attribute_extensions()[0],
    ):
        duplicate = VENDOR + "\n" + statement + "\n"
        try:
            MODULE.patch_policy(duplicate, PLATFORM, VERSIONED, API, SYSTEM_EXT)
        except MODULE.PolicyError:
            continue
        raise AssertionError("unmanaged AVC statement was accepted")


def test_marker_errors_are_rejected() -> None:
    cases = (
        VENDOR + "\n" + MODULE.BEGIN_MARKER + "\n",
        VENDOR + "\n" + MODULE.BEGIN_MARKER + "\n" + MODULE.BEGIN_MARKER + "\n",
        VENDOR + "\n" + MODULE.END_MARKER + "\n" + MODULE.BEGIN_MARKER + "\n",
    )
    for case in cases:
        try:
            MODULE.patch_policy(case, PLATFORM, VERSIONED, API, SYSTEM_EXT)
        except MODULE.PolicyError:
            continue
        raise AssertionError("invalid managed marker block was accepted")


def test_missing_symbol_is_rejected() -> None:
    try:
        MODULE.patch_policy(VENDOR, "(type hal_allocator_default)\n", VERSIONED, API, SYSTEM_EXT)
    except MODULE.PolicyError as error:
        assert "system_suspend" in str(error)
    else:
        raise AssertionError("missing platform symbol was accepted")
    try:
        MODULE.patch_policy(VENDOR, PLATFORM, VERSIONED.replace("(type qsguard_exec)", ""), API, "")
    except MODULE.PolicyError as error:
        assert "qsguard_exec" in str(error)
    else:
        raise AssertionError("missing system_ext symbol was accepted")
    for missing, expected in (
        ("(type vendor_logdump_partition)\n", "vendor_logdump_partition"),
        (
            "(typeattribute vendor_hal_qspmhal_client)\n",
            "vendor_hal_qspmhal_client",
        ),
        ("(type vendor_hal_qspmhal_service)\n", "vendor_hal_qspmhal_service"),
    ):
        try:
            MODULE.patch_policy(VENDOR.replace(missing, ""), PLATFORM, VERSIONED, API, SYSTEM_EXT)
        except MODULE.PolicyError as error:
            assert expected in str(error)
        else:
            raise AssertionError(f"missing {expected} symbol was accepted")
    for missing, expected in (
        ("(type bootanim)\n", "bootanim"),
        ("(type surfaceflinger)\n", "surfaceflinger"),
    ):
        try:
            MODULE.patch_policy(VENDOR, PLATFORM, VERSIONED.replace(missing, ""), API, SYSTEM_EXT)
        except MODULE.PolicyError as error:
            assert expected in str(error)
        else:
            raise AssertionError(f"missing {expected} symbol was accepted")


def test_contexts_are_precise_and_idempotent() -> None:
    source = (
        "/dev/0:0:0:4 u:object_r:vendor_ufs_lun4_bsg_device:s0\n"
        "/dev/0:0:0:49476 u:object_r:vendor_bsg_device:s0\n"
        "/vendor/bin/qguard u:object_r:vendor_file:s0\n"
    )
    patched = MODULE.patch_contexts(source, VENDOR, SYSTEM_EXT)
    assert "/dev/0:0:0:[0-35] u:object_r:vendor_bsg_device:s0" in patched
    assert "/dev/0:0:0:4 u:object_r:vendor_ufs_lun4_bsg_device:s0" in patched
    assert "/dev/0:0:0:49476 u:object_r:vendor_bsg_device:s0" in patched
    assert "/vendor/bin/qguard u:object_r:qsguard_exec:s0" in patched
    assert MODULE.patch_contexts(patched, VENDOR, SYSTEM_EXT) == patched
    vendor_without_bsg = VENDOR.replace("(type vendor_bsg_device)\n", "")
    metadata = MODULE.patch_contexts(
        source,
        vendor_without_bsg,
        SYSTEM_EXT,
        include_device_nodes=False,
    )
    assert "/dev/0:0:0:[0-35]" not in metadata
    assert "/vendor/bin/qguard u:object_r:qsguard_exec:s0" in metadata


def test_escaped_context_path_is_replaced_without_duplication() -> None:
    source = (
        r"/dev/0\:0\:0\:[0-35] u:object_r:device:s0" + "\n"
        "/vendor/bin/qguard u:object_r:vendor_file:s0\n"
    )
    patched = MODULE.patch_contexts(source, VENDOR, SYSTEM_EXT)
    expected = r"/dev/0\:0\:0\:[0-35] u:object_r:vendor_bsg_device:s0"
    assert patched.count(expected) == 1
    assert "/dev/0:0:0:[0-35] u:object_r:vendor_bsg_device:s0" not in patched
    assert MODULE.patch_contexts(patched, VENDOR, SYSTEM_EXT) == patched


def test_context_duplicate_and_missing_symbols_fail() -> None:
    duplicate = "/vendor/bin/qguard u:object_r:vendor_file:s0\n/vendor/bin/qguard u:object_r:qsguard_exec:s0\n"
    try:
        MODULE.patch_contexts(duplicate, VENDOR, SYSTEM_EXT)
    except MODULE.PolicyError:
        pass
    else:
        raise AssertionError("duplicate active context was accepted")
    literal_bsg_duplicates = (
        "/dev/0:0:0:0 u:object_r:device:s0\n"
        "/dev/0:0:0:1 u:object_r:device:s0\n"
    )
    try:
        MODULE.patch_contexts(literal_bsg_duplicates, VENDOR, SYSTEM_EXT)
    except MODULE.PolicyError as error:
        assert "/dev/0:0:0:[0-35]" in str(error)
    else:
        raise AssertionError("multiple literal BSG context entries were accepted")
    try:
        MODULE.patch_contexts("", VENDOR.replace("(type vendor_bsg_device)", ""), SYSTEM_EXT)
    except MODULE.PolicyError as error:
        assert "vendor_bsg_device" in str(error)
    else:
        raise AssertionError("missing BSG type was accepted")
    try:
        MODULE.patch_contexts("", VENDOR, "")
    except MODULE.PolicyError as error:
        assert "qsguard_exec" in str(error)
    else:
        raise AssertionError("missing qguard type was accepted")


def test_property_contexts_are_precise_and_idempotent() -> None:
    source = (
        "ro.vendor. u:object_r:vendor_default_prop:s0\n"
        "persist.vendor. u:object_r:vendor_default_prop:s0\n"
        "vendor. u:object_r:vendor_default_prop:s0\n"
        "ro.vendor.display. u:object_r:vendor_display_prop:s0\n"
        "ro.vendor.mi_sf. u:object_r:vendor_default_prop:s0\n"
        "persist.vendor.disable_idle_fps u:object_r:vendor_default_prop:s0\n"
    )
    patched = MODULE.patch_property_contexts(source, VENDOR, API)
    for key, is_prefix in MODULE.PROPERTY_CONTEXT_RULES:
        match_operation = "prefix" if is_prefix else "exact"
        expected = f"{key} {MODULE.PROPERTY_CONTEXT_LABEL} {match_operation}"
        assert sum(line == expected for line in patched.splitlines()) == 1
    assert "ro.vendor. u:object_r:vendor_default_prop:s0" in patched
    assert "persist.vendor. u:object_r:vendor_default_prop:s0" in patched
    assert "vendor. u:object_r:vendor_default_prop:s0" in patched
    assert "ro.vendor.display. u:object_r:vendor_display_prop:s0" in patched
    assert MODULE.patch_property_contexts(patched, VENDOR, API) == patched


def test_property_context_conflicts_and_missing_policy_fail() -> None:
    conflict_cases = (
        (
            "ro.vendor.mi_sf. u:object_r:vendor_default_prop:s0\n"
            "ro.vendor.mi_sf.ltpo.support u:object_r:vendor_default_prop:s0\n"
        ),
        (
            "persist.vendor.disable_idle_fps.threshold "
            "u:object_r:vendor_default_prop:s0\n"
            "persist.vendor.disable_idle_fps.threshold "
            "u:object_r:vendor_display_prop:s0\n"
        ),
        (
            "ro.vendor.mi_sf. u:object_r:vendor_default_prop:s0\n"
            "ro.vendor.mi_sf. u:object_r:vendor_display_prop:s0\n"
        ),
    )
    for conflict in conflict_cases:
        try:
            MODULE.patch_property_contexts(conflict, VENDOR, API)
        except MODULE.PolicyError:
            continue
        raise AssertionError("conflicting property context was accepted")

    for missing_policy, expected in (
        (
            VENDOR.replace("(type vendor_display_prop)\n", ""),
            "vendor_display_prop",
        ),
        (
            VENDOR.replace(
                "(allow surfaceflinger_202504 vendor_display_prop "
                "(file (read getattr map open)))\n",
                "",
            ),
            "file",
        ),
        (
            VENDOR.replace(
                "(allow system_app_202504 vendor_display_prop "
                "(file (read getattr map open)))\n",
                "",
            ),
            "system_app_202504",
        ),
    ):
        try:
            MODULE.patch_property_contexts("", missing_policy, API)
        except MODULE.PolicyError as error:
            assert expected in str(error)
        else:
            raise AssertionError("missing property policy contract was accepted")


def test_no_broad_vendor_default_prop_allow_is_generated() -> None:
    patched = MODULE.patch_policy(VENDOR, PLATFORM, VERSIONED, API, SYSTEM_EXT)
    forbidden_targets = (
        "surfaceflinger",
        "system_server",
        "system_app",
    )
    for domain in forbidden_targets:
        assert f"(allow {domain} vendor_default_prop" not in patched

def test_property_selectors_and_value_types_survive() -> None:
    prefix = "persist.vendor.disable_idle_fps u:object_r:legacy_prop:s0\n"
    exact = "persist.vendor.disable_idle_fps u:object_r:old_prop:s0 exact bool\n"
    result = MODULE.patch_property_contexts(prefix + exact, VENDOR, API)
    assert prefix in result
    assert "persist.vendor.disable_idle_fps u:object_r:vendor_display_prop:s0 exact bool\n" in result
    assert MODULE.patch_property_contexts(result, VENDOR, API) == result
    assert MODULE.contains_typeattributeset_members(
        "(typeattributeset attr (first))\n(typeattributeset attr (second))",
        "attr", ("first", "second"))
    assert not MODULE.contains_typeattributeset_members(
        "(typeattributeset attr (not excluded))", "attr", ("excluded",))


def test_specific_split_policy_label_is_preserved() -> None:
    source = "persist.vendor.mi_sf.dynamic.log u:object_r:sf_dynamic_log_prop:s0 exact int\n"
    policy = ("(type sf_dynamic_log_prop)\n"
              "(allow domain sf_dynamic_log_prop (file (read getattr map open)))\n")
    result = MODULE.patch_property_contexts(source, VENDOR, API, policy)
    assert source in result
    assert MODULE.patch_property_contexts(result, VENDOR, API, policy) == result
    for incomplete in [policy.splitlines()[0], policy.splitlines()[1]]:
        try:
            MODULE.patch_property_contexts(source, VENDOR, API, incomplete)
        except MODULE.PolicyError:
            pass
        else:
            raise AssertionError("An unproven specific label must still fail")


def test_property_bundle_preserves_prefix_and_exact_selectors() -> None:
    source = (
        "# Existing vendor/ODM legacy prefixes must retain their labels.\n"
        "persist.vendor.disable_idle_fps u:object_r:legacy_prop:s0\n"
        "persist.vendor.disable_idle_fps.threshold u:object_r:legacy_prop:s0\n"
        "\n" + MERGER.CONTEXT_BEGIN_MARKER + "\n"
        "vendor.qc2.log.msg u:object_r:vendor_video_qcom_prop:s0\n"
        + MERGER.CONTEXT_END_MARKER + "\n"
    )
    fragment = "ro.vendor.nfc. u:object_r:vendor_nfc_mi_prop:s0\n"
    patched = MODULE.patch_property_contexts(source, VENDOR, API)
    for filename in ("vendor_property_contexts", "precompiled_property_contexts"):
        merged = MODULE.merge_property_contexts_bundle(patched, fragment)
        normalized = MERGER.normalize_managed_contexts(merged, "vendor_property_contexts")
        for key in (
            "persist.vendor.disable_idle_fps",
            "persist.vendor.disable_idle_fps.threshold",
        ):
            assert f"{key} u:object_r:legacy_prop:s0\n" in normalized, filename
            assert f"{key} {MODULE.PROPERTY_CONTEXT_LABEL} exact\n" in normalized, filename
        assert MODULE.patch_property_contexts(normalized, VENDOR, API) == normalized
        assert MODULE.merge_property_contexts_bundle(normalized, fragment) == normalized
        assert MERGER.normalize_managed_contexts(normalized, "vendor_property_contexts") == normalized
        assert source.splitlines()[0] in normalized


def test_property_bundle_overrides_only_the_matching_selector() -> None:
    target = (
        "ro.vendor.feature u:object_r:prefix_prop:s0\n"
        "ro.vendor.feature u:object_r:old_prop:s0 exact bool\n"
    )
    fragment = "ro.vendor.feature u:object_r:new_prop:s0 exact bool\n"
    merged = MODULE.merge_property_contexts_bundle(target, fragment)
    assert "ro.vendor.feature u:object_r:prefix_prop:s0\n" in merged
    assert fragment in merged
    assert "old_prop" not in merged
    assert MODULE.merge_property_contexts_bundle(merged, fragment) == merged


def test_property_bundle_verification_uses_selector_and_value() -> None:
    prefix = "persist.radio.oplus.qcrild_start u:object_r:radio_prop:s0\n"
    exact = "persist.radio.oplus.qcrild_start u:object_r:radio_control_prop:s0 exact int\n"
    source = prefix + exact
    merged = MODULE.merge_property_contexts_bundle(source, prefix)
    assert exact in merged
    MODULE.verify_property_contexts_bundle(merged, prefix)
    MODULE.verify_property_contexts_bundle(merged, exact)
    MODULE.verify_property_contexts_bundle(
        "persist.radio.oplus.qcrild_start u:object_r:radio_prop:s0 prefix\n" + exact, prefix
    )
    assert set(MODULE.property_contexts_bundle_entries(source)) == {
        "persist.radio.oplus.qcrild_start prefix", "persist.radio.oplus.qcrild_start exact"
    }
    MODULE.validate_property_contexts_bundle(
        source, "(type radio_prop)\n(type radio_control_prop)\n"
    )
    for target, fragment in (
        (exact, prefix),
        (prefix + prefix + exact, prefix),
        (source.replace("radio_prop:s0", "wrong_prop:s0"), prefix),
        (source.replace("exact int", "exact bool"), exact),
        (source, exact.replace("exact int", "exact")),
    ):
        try:
            MODULE.verify_property_contexts_bundle(target, fragment)
        except MODULE.PolicyError:
            continue
        raise AssertionError("A missing, duplicate, or wrong property assignment was accepted")
    try:
        MODULE.validate_property_contexts_bundle(source, "(type radio_prop)\n")
    except MODULE.PolicyError:
        pass
    else:
        raise AssertionError("Missing exact property type was accepted")


def test_property_bundle_invalid_or_conflicting_selectors_fail() -> None:
    for target, fragment in (
        ("", "ro.vendor.feature u:object_r:new_prop:s0 invalid\n"),
        ("", "ro.vendor.feature not-a-label\n"),
        ("", "# Empty bundle\n"),
        ("", "ro.vendor.feature\n"),
        ("", "ro.vendor.feature u:object_r:new_prop:s0\n"
         "ro.vendor.feature u:object_r:new_prop:s0 prefix\n"),
        ("ro.vendor.feature u:object_r:old_prop:s0 exact bool\n"
         "ro.vendor.feature u:object_r:conflicting_prop:s0 exact bool\n",
         "ro.vendor.feature u:object_r:new_prop:s0 exact bool\n"),
    ):
        try:
            MODULE.merge_property_contexts_bundle(target, fragment)
        except (MODULE.PolicyError, MODULE.SELINUX_MERGER.MergeError):
            continue
        raise AssertionError("An invalid/conflicting property bundle was accepted")


def test_property_bundle_cli_and_strict_check_before_install() -> None:
    with tempfile.TemporaryDirectory(prefix="vendor-avc-property-test-") as temporary_dir:
        root = Path(temporary_dir)
        policies = {
            "policy": MODULE.patch_policy(VENDOR, PLATFORM, VERSIONED, API, SYSTEM_EXT),
            "platform-policy": PLATFORM,
            "versioned-policy": VERSIONED,
            "system-ext-policy": SYSTEM_EXT,
        }
        check_args: list[str] = []
        for argument, content in policies.items():
            path = root / argument
            path.write_text(content, encoding="utf-8", newline="\n")
            check_args += ["--" + argument, str(path)]
        fragment = root / "bundle"
        fragment.write_text("ro.vendor.nfc. u:object_r:vendor_nfc_mi_prop:s0\n", encoding="utf-8")
        for filename in ("vendor_property_contexts", "precompiled_property_contexts"):
            contexts = root / filename
            source = (
                "persist.vendor.disable_idle_fps u:object_r:legacy_prop:s0\n"
                "persist.vendor.disable_idle_fps.threshold u:object_r:legacy_prop:s0\n"
            )
            contexts.write_text(
                MODULE.patch_property_contexts(source, VENDOR, API),
                encoding="utf-8", newline="\n",
            )
            command = [sys.executable, "-B", str(MODULE_PATH), "merge-property-contexts",
                       "--contexts", str(contexts), "--fragment", str(fragment),
                       "--output", str(contexts)]
            result = subprocess.run(command, text=True, capture_output=True)
            assert result.returncode == 0, result.stderr
            before = contexts.read_text(encoding="utf-8")
            result = subprocess.run(command, text=True, capture_output=True)
            assert result.returncode == 0, result.stderr
            assert contexts.read_text(encoding="utf-8") == before
            check = [sys.executable, "-B", str(MODULE_PATH), *check_args,
                     "--property-contexts", str(contexts), "--api-version", API, "--check"]
            result = subprocess.run(check, text=True, capture_output=True)
            assert result.returncode == 0, result.stderr
            missing = before.replace(
                "persist.vendor.disable_idle_fps " + MODULE.PROPERTY_CONTEXT_LABEL + " exact\n", ""
            )
            assert missing != before
            contexts.write_text(missing, encoding="utf-8", newline="\n")
            result = subprocess.run(check, text=True, capture_output=True)
            assert result.returncode == 1
            assert "MI-SF" in result.stderr
            assert contexts.read_text(encoding="utf-8") == missing

    apply = MODULE_PATH.with_name("apply.sh").read_text(encoding="utf-8")
    merge_function = apply[apply.index("merge_bundle_contexts_file() {"):apply.index("verify_context_merge_idempotent() {")]
    assert "vendor_property_contexts|precompiled_property_contexts)" in merge_function
    assert '"$policy_patcher" merge-property-contexts' in merge_function
    precheck_start = apply.index("# Verify both property outputs before")
    install_start = apply.index("# Install source-vendor merge outputs first")
    precheck = apply[precheck_start:install_start]
    assert '"$temporary_vendor_property_contexts" "$temporary_precompiled_property_contexts"' in precheck
    assert '--property-contexts "$generated_property_contexts"' in precheck
    assert "--check" in precheck


def test_property_bundle_validation_cli_and_shell_ownership() -> None:
    prefix = "persist.radio.oplus.qcrild_start u:object_r:radio_prop:s0\n"
    exact = "persist.radio.oplus.qcrild_start u:object_r:radio_control_prop:s0 exact int\n"
    with tempfile.TemporaryDirectory(prefix="vendor-avc-selector-test-") as temporary_dir:
        root = Path(temporary_dir)
        prefix_file, exact_file = root/"prefix", root/"exact"
        policy, contexts = root/"policy", root/"contexts"
        prefix_file.write_text(prefix, encoding="utf-8")
        exact_file.write_text(exact, encoding="utf-8")
        policy.write_text("(type radio_prop)\n(type radio_control_prop)\n", encoding="utf-8")
        contexts.write_text(prefix+exact, encoding="utf-8")
        base = [sys.executable, "-B", str(MODULE_PATH)]
        for fragment in (prefix_file, exact_file):
            for command, extras in (
                ("validate-property-contexts", ["--policy", str(policy)]),
                ("verify-property-contexts", ["--contexts", str(contexts)]),
                ("property-context-keys", []),
            ):
                result = subprocess.run(base+[command, "--fragment", str(fragment), *extras],
                                        text=True, capture_output=True)
                assert result.returncode == 0, result.stderr
        contexts.write_text(exact, encoding="utf-8")
        result = subprocess.run(base+["verify-property-contexts", "--fragment", str(prefix_file),
                                      "--contexts", str(contexts)], text=True, capture_output=True)
        assert result.returncode == 1
        assert contexts.read_text(encoding="utf-8") == exact

        apply = MODULE_PATH.with_name("apply.sh").read_text(encoding="utf-8")
        assert 'python3 "$selinux_merger" batch-context-bundles' in apply
        assert "--mode check-ownership" in apply
        assert '--manifest "$bundle_context_manifest"' in apply
        assert 'guard-policy-fragments' in apply
        manifest_ok = root / "manifest_ok.tsv"
        manifest_ok.write_text(
            f"first\tprecompiled_property_contexts\t{prefix_file}\n"
            f"second\tprecompiled_property_contexts\t{exact_file}\n",
            encoding="utf-8",
            newline="\n",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(MERGER_PATH),
                "batch-context-bundles",
                "--mode",
                "check-ownership",
                "--manifest",
                str(manifest_ok),
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
        manifest_collision = root / "manifest_collision.tsv"
        manifest_collision.write_text(
            f"first\tprecompiled_property_contexts\t{prefix_file}\n"
            f"second\tprecompiled_property_contexts\t{prefix_file}\n",
            encoding="utf-8",
            newline="\n",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(MERGER_PATH),
                "batch-context-bundles",
                "--mode",
                "check-ownership",
                "--manifest",
                str(manifest_collision),
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert result.returncode != 0
        assert "qcrild_start prefix" in result.stderr
        for name, next_name, command in (
            ("validate_context_fragment", "verify_context_fragment_applied", "validate-property-contexts"),
            ("verify_context_fragment_applied", "merge_bundle_contexts_file", "verify-property-contexts"),
        ):
            body = apply[apply.index(name+"() {"):apply.index(next_name+"() {")]
            assert 'local target_name="${3:-}"' in body
            assert command in body


def test_optional_donor_types_are_guarded_while_required_types_fail_closed() -> None:
    split_policies = [
        VENDOR,
        PLATFORM,
        VERSIONED,
        "(type zygote)\n(type vendor_hal_perf_default)\n(type system_prop)\n(type platform_app)\n",
    ]
    fragment = (
        ";; Optional Xiaomi donor and SDK-versioned rules\n"
        "(allow cameramind_app vendor_hal_perf_default (binder (call)))\n"
        "(allow cameramind_app zygote (unix_stream_socket (getopt)))\n"
        "(allow updater zygote (unix_stream_socket (getopt)))\n"
        "(allow untrusted_app_30 zygote (unix_stream_socket (getopt)))\n"
        "(allow platform_app_36 system_prop (property_service (set)))\n"
        "(allow platform_app system_prop (property_service (set)))\n"
        "(typeattributeset vendor_hal_qspmhal_client (bootanim cameramind_app surfaceflinger))\n"
    )
    # 1. When optional donor types are absent, their rules/members are cleanly dropped
    guarded, omitted = MODULE.guard_bundle_policy_fragment(fragment, API, split_policies)
    assert omitted == ["cameramind_app", "updater", "untrusted_app_30", "platform_app_36"]
    assert "cameramind_app" not in guarded
    assert "updater" not in guarded
    assert "untrusted_app_30" not in guarded
    assert "platform_app_36" not in guarded
    assert "(allow platform_app system_prop (property_service (set)))" in guarded
    assert (
        "(typeattributeset vendor_hal_qspmhal_client (bootanim surfaceflinger))"
        in guarded
    )

    # 2. When all donor types exist in split policy, 100% of rules survive untouched
    full_policies = [
        *split_policies,
        "(type cameramind_app)\n(type updater)\n(type untrusted_app_30)\n(type platform_app_36)\n",
    ]
    kept, omitted_full = MODULE.guard_bundle_policy_fragment(fragment, API, full_policies)
    assert omitted_full == []
    assert kept == fragment

    # 3. Missing core vendor/HAL/platform types still fail closed
    broken = "(allow platform_app missing_core_vendor_hal_type (binder (call)))\n"
    try:
        MODULE.guard_bundle_policy_fragment(broken, API, full_policies)
    except MODULE.PolicyError as error:
        assert "missing_core_vendor_hal_type" in str(error)
    else:
        raise AssertionError("missing required core type was accepted")

    # 4. Cross-partition qsguard_exec movement (e.g. from system_ext to plat_sepolicy) works
    patched_cross = MODULE.patch_policy(
        VENDOR, PLATFORM + "(type qsguard_exec)\n", VERSIONED, API, ""
    )
    assert MODULE.BEGIN_MARKER in patched_cross
    ctx_cross = MODULE.patch_contexts(
        "/vendor/bin/qguard u:object_r:vendor_file:s0\n",
        VENDOR,
        "",
        extra_policy="(type qsguard_exec)\n",
    )
    assert "/vendor/bin/qguard u:object_r:qsguard_exec:s0" in ctx_cross

    # 5. Batch CLI guard-policy-fragments handles cross-fragment declarations
    with tempfile.TemporaryDirectory(prefix="vendor-avc-guard-cli-") as tmp:
        root = Path(tmp)
        pol = root / "base.cil"
        pol.write_text("(type init_202504)\n(type object_r)\n", encoding="utf-8")
        f1_in, f1_out = root / "f1.in", root / "f1.out"
        f2_in, f2_out = root / "f2.in", root / "f2.out"
        f1_in.write_text("(type custom_prop)\n(roletype object_r custom_prop)\n", encoding="utf-8")
        f2_in.write_text(
            "(allow init_${API_VERSION} custom_prop (file (read)))\n"
            "(allow cameramind_app custom_prop (file (read)))\n",
            encoding="utf-8",
        )
        res = subprocess.run(
            [
                sys.executable,
                "-B",
                str(MODULE_PATH),
                "guard-policy-fragments",
                "--api-version",
                API,
                "--policy",
                str(pol),
                "--fragment-pair",
                str(f1_in),
                str(f1_out),
                "--fragment-pair",
                str(f2_in),
                str(f2_out),
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert res.returncode == 0, res.stderr
        assert "cameramind_app" in res.stderr
        assert f2_out.read_text(encoding="utf-8").strip() == (
            "(allow init_202504 custom_prop (file (read)))"
        )


if __name__ == "__main__":
    test_patch_is_complete_and_idempotent()
    test_fragment_body_is_marker_free_for_unified_merge()
    test_unified_policy_accepts_extended_attribute_set()
    test_context_generation_uses_the_merged_temporary_policy()
    test_old_managed_fragment_is_upgraded()
    test_unmanaged_duplicate_is_rejected()
    test_marker_errors_are_rejected()
    test_missing_symbol_is_rejected()
    test_contexts_are_precise_and_idempotent()
    test_escaped_context_path_is_replaced_without_duplication()
    test_context_duplicate_and_missing_symbols_fail()
    test_property_contexts_are_precise_and_idempotent()
    test_property_selectors_and_value_types_survive()
    test_specific_split_policy_label_is_preserved()
    test_property_bundle_preserves_prefix_and_exact_selectors()
    test_property_bundle_overrides_only_the_matching_selector()
    test_property_bundle_verification_uses_selector_and_value()
    test_property_bundle_invalid_or_conflicting_selectors_fail()
    test_property_bundle_cli_and_strict_check_before_install()
    test_property_bundle_validation_cli_and_shell_ownership()
    test_optional_donor_types_are_guarded_while_required_types_fail_closed()
    test_property_context_conflicts_and_missing_policy_fail()
    test_no_broad_vendor_default_prop_allow_is_generated()
    print("patch_vendor_avc_policy tests passed")
