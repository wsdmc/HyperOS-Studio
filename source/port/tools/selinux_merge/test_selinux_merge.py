#!/usr/bin/env python3
"""Behavioural tests for the unified SELinux merge interface."""

from __future__ import annotations

import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import selinux_merge as merger


def test_cil_merge_keeps_target_genfscon() -> None:
    target = """(type target_domain)
(typeattributeset base_typeattr_1_202504 (domain))
(typeattributeset shared_attr (target_domain))
(genfscon proc \"/same\" (u object_r target_proc ((s0) (s0))))
"""
    source = """(type source_domain)
(typeattributeset base_typeattr_1_202504 (domain))
(typeattributeset shared_attr (source_domain))
(genfscon proc \"/same\" (u object_r source_proc ((s0) (s0))))
(genfscon proc \"/source\" (u object_r source_proc ((s0) (s0))))
"""
    merged, added, conflicts, attrs = merger.merge_cil(target, source)
    assert "(type source_domain)" in merged
    assert "(typeattributeset shared_attr (target_domain source_domain))" in merged
    assert "target_proc" in merged and "source_proc" not in merged.split('(genfscon proc \"/same\"', 1)[1].split("\n", 1)[0]
    assert added == 2
    assert conflicts == 1
    assert attrs == 1
    rerun, rerun_added, rerun_conflicts, rerun_attrs = merger.merge_cil(merged, source)
    assert rerun == merged
    assert rerun_added == 0
    assert rerun_conflicts == 1
    assert rerun_attrs == 1


def test_cil_merge_rejects_incompatible_base_typeattr() -> None:
    target = "(typeattributeset base_typeattr_1_202504 (domain))\n"
    source = "(typeattributeset base_typeattr_1_202504 (appdomain))\n"
    try:
        merger.merge_cil(target, source)
    except merger.MergeError as error:
        assert "base_typeattr ABI 不兼容" in str(error)
    else:
        raise AssertionError("expected an incompatible base_typeattr error")


def test_cil_merge_preserves_additive_assignments() -> None:
    target = """(typeattributeset shared_attr (target_a))
(typeattributeset shared_attr (target_b))
(typeattributeset shared_attr (and domain (not excluded)))
"""
    source = """(typeattributeset shared_attr (target_a source_a))
(typeattributeset shared_attr (source_b))
(typeattributeset shared_attr (not another_attr))
"""
    merged, _, _, _ = merger.merge_cil(target, source)
    assert merged.startswith(target)
    assert "(typeattributeset shared_attr (source_a))" in merged
    assert "(typeattributeset shared_attr (source_b))" in merged
    assert "(typeattributeset shared_attr (not another_attr))" in merged
    assert merger.merge_cil(merged, source)[0] == merged
    # Multiple source assignments must never use source offsets to replace
    # unrelated target statements, including a previously absent attribute.
    for initial in ["", "(typeattributeset shared_attr (target_a))\n"]:
        result = merger.merge_cil(initial, source)[0]
        assert merger.merge_cil(result, source)[0] == result
        assert "source_a" in result and "source_b" in result
    for policy in ["(class file (read))\n(class file (write))\n"]:
        try:
            merger.build_key_map(merger.split_cil_statements(policy))
        except merger.MergeError:
            pass
        else:
            raise AssertionError("Conflicting declarations must fail")


def test_fragments_preserve_existing_base_assignments() -> None:
    target = ("(typeattributeset base_typeattr_1 (and domain (not a)))\n"
              "(typeattributeset base_typeattr_1 (and domain (not b)))\n")
    result = merger.merge_policy_fragments(target, ["(allow a b (file (read)))"], "202404")[0]
    assert result.startswith(target)
    assert merger.merge_policy_fragments(result, ["(allow a b (file (read)))"], "202404")[0] == result
    try:
        merger.merge_policy_fragments(target, ["(typeattributeset base_typeattr_1 (new_type))"], "202404")
    except merger.MergeError:
        pass
    else:
        raise AssertionError("Fragments must not silently change generated ABI sets")


def test_context_merge_keeps_target_service_label() -> None:
    target = "service.default u:object_r:target_service:s0\n"
    source = "service.default u:object_r:source_service:s0\nservice.extra u:object_r:extra_service:s0\n"
    merged, added, conflicts, unavailable = merger.merge_contexts(
        target,
        source,
        "vendor_service_contexts",
    )
    assert "target_service" in merged
    assert "source_service" not in merged
    assert "service.extra u:object_r:extra_service:s0" in merged
    assert (added, conflicts, unavailable) == (1, 1, 0)


def test_context_merge_collapses_old_and_new_markers() -> None:
    target = (
        "service.base u:object_r:base_service:s0\n"
        f"{merger.LEGACY_CONTEXT_BEGIN_MARKER}\n"
        "# legacy note\n\n"
        "service.legacy u:object_r:legacy_service:s0\n"
        f"{merger.LEGACY_CONTEXT_END_MARKER}\n"
        f"{merger.CONTEXT_BEGIN_MARKER}\n"
        "service.current u:object_r:current_service:s0\n"
        f"{merger.CONTEXT_END_MARKER}\n"
    )
    merged, added, conflicts, unavailable = merger.merge_contexts(
        target,
        "service.new u:object_r:new_service:s0\n",
        "vendor_service_contexts",
    )
    assert merged.count(merger.CONTEXT_BEGIN_MARKER) == 1
    assert merger.LEGACY_CONTEXT_BEGIN_MARKER not in merged
    assert "# legacy note" in merged
    for service in ("legacy_service", "current_service", "new_service"):
        assert service in merged
    assert (added, conflicts, unavailable) == (1, 0, 0)


def test_context_merge_matches_escaped_path_spellings() -> None:
    target = r"/vendor/bin/foo u:object_r:target_exec:s0" + "\n"
    source = "/vendor/bin/foo u:object_r:source_exec:s0\n"
    merged, added, conflicts, unavailable = merger.merge_contexts(
        target,
        source,
        "vendor_file_contexts",
    )
    assert merged == target
    assert (added, conflicts, unavailable) == (0, 1, 0)
    source_new = r"/vendor/bin/new\:foo u:object_r:new_exec:s0" + "\n"
    merged_new, _, _, _ = merger.merge_contexts(
        target,
        source_new,
        "vendor_file_contexts",
    )
    assert r"/vendor/bin/new\:foo u:object_r:new_exec:s0" in merged_new


def test_context_normalization_places_managed_block_last() -> None:
    target = (
        "service.base u:object_r:base_service:s0\n"
        f"{merger.CONTEXT_BEGIN_MARKER}\n"
        "service.imported u:object_r:imported_service:s0\n"
        f"{merger.CONTEXT_END_MARKER}\n"
        "service.patch u:object_r:patch_service:s0\n"
    )
    normalized = merger.normalize_managed_contexts(
        target,
        "vendor_service_contexts",
    )
    assert normalized.index("service.patch") < normalized.index(
        merger.CONTEXT_BEGIN_MARKER
    )
    assert normalized.endswith(f"{merger.CONTEXT_END_MARKER}\n")
    assert (
        merger.normalize_managed_contexts(normalized, "vendor_service_contexts")
        == normalized
    )


def test_seapp_fallback_checks_domain_and_selector_conflicts() -> None:
    target = (
        "user=_app seinfo=platform name=com.example.same "
        "domain=known_domain type=known_data levelFrom=all\n"
    )
    source = (
        "user=_app seinfo=platform name=com.example.same "
        "domain=other_known_domain type=known_data levelFrom=all\n"
        "user=_app seinfo=platform name=com.example.unknown "
        "domain=missing_domain type=known_data levelFrom=all\n"
    )
    merged, added, conflicts, unavailable = merger.merge_contexts(
        target,
        source,
        "vendor_seapp_contexts",
        {"known_domain", "other_known_domain", "known_data"},
    )
    assert merged == target
    assert (added, conflicts, unavailable) == (0, 1, 1)


def test_incompatible_cil_uses_existing_type_context_fallback() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        target = root / "target"
        source = root / "source"
        output = root / "output"
        target.mkdir()
        source.mkdir()
        (target / "vendor_sepolicy.cil").write_text(
            "(type target_domain)\n"
            "(type known_file)\n"
            "(typeattributeset base_typeattr_1_202504 (domain))\n",
            encoding="utf-8",
        )
        (source / "vendor_sepolicy.cil").write_text(
            "(type source_domain)\n"
            "(type unknown_file)\n"
            "(typeattributeset base_typeattr_1_202504 (appdomain))\n",
            encoding="utf-8",
        )
        (target / "vendor_file_contexts").write_text(
            "/vendor/target u:object_r:known_file:s0\n", encoding="utf-8"
        )
        (source / "vendor_file_contexts").write_text(
            "/vendor/known u:object_r:known_file:s0\n"
            "/vendor/unknown u:object_r:unknown_file:s0\n",
            encoding="utf-8",
        )
        for directory in (target, source):
            (directory / "plat_sepolicy_vers.txt").write_text(
                "202504\n", encoding="utf-8"
            )
            (directory / "genfs_labels_version.txt").write_text(
                "1\n", encoding="utf-8"
            )
        merger.merge_directories(target, source, output)
        assert not (output / "vendor_sepolicy.cil").exists()
        merged_contexts = (output / "vendor_file_contexts").read_text(encoding="utf-8")
        assert "/vendor/known" in merged_contexts
        assert "/vendor/unknown" not in merged_contexts


def test_incompatible_fallback_ignores_patch_owned_types() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        target = root / "target"
        source = root / "source"
        output = root / "output"
        target.mkdir()
        source.mkdir()
        (target / "vendor_sepolicy.cil").write_text(
            "(type native_file)\n"
            "(typeattributeset base_typeattr_1_202504 (domain))\n"
            f"{merger.POLICY_BEGIN_MARKER}\n"
            "(type patch_owned_file)\n"
            f"{merger.POLICY_END_MARKER}\n",
            encoding="utf-8",
        )
        (source / "vendor_sepolicy.cil").write_text(
            "(type source_domain)\n"
            "(typeattributeset base_typeattr_1_202504 (appdomain))\n",
            encoding="utf-8",
        )
        (target / "vendor_file_contexts").write_text(
            "/vendor/native u:object_r:native_file:s0\n", encoding="utf-8"
        )
        (source / "vendor_file_contexts").write_text(
            "/vendor/from-source u:object_r:patch_owned_file:s0\n",
            encoding="utf-8",
        )
        for directory in (target, source):
            (directory / "plat_sepolicy_vers.txt").write_text(
                "202504\n", encoding="utf-8"
            )
            (directory / "genfs_labels_version.txt").write_text(
                "1\n", encoding="utf-8"
            )
        merger.merge_directories(target, source, output)
        merged_contexts = (output / "vendor_file_contexts").read_text(
            encoding="utf-8"
        )
        assert "/vendor/from-source" not in merged_contexts


def test_directory_merge_writes_expected_files() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        target = root / "target"
        source = root / "source"
        output = root / "output"
        target.mkdir()
        source.mkdir()
        (target / "vendor_sepolicy.cil").write_text(
            "(type target_domain)\n(typeattributeset base_typeattr_1_202504 (domain))\n",
            encoding="utf-8",
        )
        (source / "vendor_sepolicy.cil").write_text(
            "(type source_domain)\n(typeattributeset base_typeattr_1_202504 (domain))\n",
            encoding="utf-8",
        )
        for directory in (target, source):
            (directory / "plat_sepolicy_vers.txt").write_text(
                "202504\n", encoding="utf-8"
            )
            (directory / "genfs_labels_version.txt").write_text(
                "1\n", encoding="utf-8"
            )
        (target / "vendor_service_contexts").write_text(
            "service.target u:object_r:target_service:s0\n", encoding="utf-8"
        )
        (source / "vendor_service_contexts").write_text(
            "service.source u:object_r:source_service:s0\n", encoding="utf-8"
        )
        merger.merge_directories(target, source, output)
        assert "source_domain" in (output / "vendor_sepolicy.cil").read_text(encoding="utf-8")
        assert "service.source" in (output / "vendor_service_contexts").read_text(encoding="utf-8")


def test_policy_fragments_share_one_managed_block_and_expand_api() -> None:
    target = """(typeattributeset vendor_hal_display_color_client (platform_app))
;; BEGIN common/fix_vendor_avc evidence-backed rules
(allow old_domain old_type (file (read)))
;; END common/fix_vendor_avc evidence-backed rules
"""
    avc = "(allow ${API_VERSION}_domain target_type (file (read)))\n"
    display = """(allow servicemanager_${API_VERSION} display_server (binder (call)))
(typeattributeset vendor_hal_display_color_client (system_server_${API_VERSION}))
"""
    merged, added, conflicts, attrs = merger.merge_policy_fragments(
        target, [avc, display], "202504"
    )
    assert merger.POLICY_BEGIN_MARKER in merged
    assert merger.LEGACY_AVC_BEGIN_MARKER not in merged
    assert merged.count(merger.POLICY_BEGIN_MARKER) == 1
    assert "202504_domain" in merged
    assert "system_server_202504" in merged
    assert "platform_app system_server_202504" in merged
    assert added == 2
    assert conflicts == 0
    assert attrs == 1
    rerun, rerun_added, _, _ = merger.merge_policy_fragments(
        merged, [avc, display], "202504"
    )
    assert rerun == merged
    assert rerun_added == 0


def test_policy_fragment_rejects_unresolved_variable() -> None:
    try:
        merger.merge_policy_fragments("", ["(type ${UNKNOWN})"], "202504")
    except merger.MergeError as error:
        assert "未支持的变量" in str(error)
    else:
        raise AssertionError("expected unresolved variable to fail")


def test_policy_fragment_can_replace_legacy_provider_block() -> None:
    target = (
        "(type old_domain)\n"
        f"{merger.LEGACY_AVC_BEGIN_MARKER}\n"
        "(allow old_domain old_type (file (read)))\n"
        f"{merger.LEGACY_AVC_END_MARKER}\n"
    )
    replacement = "(allow old_domain new_type (file (write)))\n"
    merged, _, _, _ = merger.merge_policy_fragments(
        target,
        [replacement],
        "202504",
        ((merger.LEGACY_AVC_BEGIN_MARKER, merger.LEGACY_AVC_END_MARKER),),
    )
    assert "old_type" not in merged
    assert "new_type" in merged


def test_version_markers_are_required_and_must_match() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        target = root / "target"
        source = root / "source"
        output = root / "output"
        target.mkdir()
        source.mkdir()
        for directory, version in ((target, "202504"), (source, "202505")):
            (directory / "vendor_sepolicy.cil").write_text(
                "(typeattributeset base_typeattr_1_202504 (domain))\n",
                encoding="utf-8",
            )
            (directory / "plat_sepolicy_vers.txt").write_text(
                version + "\n", encoding="utf-8"
            )
            (directory / "genfs_labels_version.txt").write_text(
                "1\n", encoding="utf-8"
            )
        try:
            merger.merge_directories(target, source, output)
        except merger.MergeError as error:
            assert "版本标记不一致" in str(error)
        else:
            raise AssertionError("expected version mismatch to fail")



def test_property_exact_and_prefix_are_distinct():
    target=("persist.vendor.example u:object_r:exact_prop:s0 exact int\n"
            "persist.vendor.example u:object_r:prefix_prop:s0\n")
    source="persist.vendor.example u:object_r:other_prop:s0 prefix\n"
    merged,added,conflicts,missing=merger.merge_contexts(target,source,"vendor_property_contexts")
    assert merged==target
    assert (added,conflicts,missing)==(0,1,0)
    assert merger.context_key("vendor_property_contexts",target.splitlines()[0]) != merger.context_key("vendor_property_contexts",target.splitlines()[1])
    try:
        merger.merge_contexts(target+"persist.vendor.example u:object_r:bad_prop:s0 exact int\n","","vendor_property_contexts")
    except merger.MergeError:
        pass
    else:
        raise AssertionError("Conflicting exact assignments must still fail")


def test_context_escaped_assignments_deduplicate_across_blocks() -> None:
    first = r"/(vendor|odm)/lib(64)?/libarc.ion\.so u:object_r:same_process_hal_file:s0"
    second = r"/(vendor|odm)/lib(64)?/libarc\.ion\.so u:object_r:same_process_hal_file:s0"
    target = (
        "# base note\n" + first + "\n\n" + second + "\n"
        + merger.CONTEXT_BEGIN_MARKER + "\n# managed note\n\n"
        + second + "\n" + merger.CONTEXT_END_MARKER + "\n"
    )
    merged, added, conflicts, missing = merger.merge_contexts(
        target, second + "\n", "vendor_file_contexts"
    )
    assert (added, conflicts, missing) == (0, 0, 0)
    assert first in merged and second not in merged
    assert "# base note" in merged and "# managed note\n\n" in merged
    assert merger.merge_contexts(merged, second + "\n", "vendor_file_contexts")[0] == merged


def test_context_escaped_source_keeps_first_spelling() -> None:
    first = r"/vendor/lib64/libarc\.ion\.so u:object_r:same_process_hal_file:s0"
    second = r"/vendor/lib64/libarc.ion\.so u:object_r:same_process_hal_file:s0"
    source = first + "\n" + second + "\n"
    merged, added, conflicts, missing = merger.merge_contexts(
        "", source, "vendor_file_contexts"
    )
    assert first in merged and second not in merged
    assert (added, conflicts, missing) == (1, 0, 0)
    rerun = merger.merge_contexts(merged, source, "vendor_file_contexts")
    assert rerun == (merged, 0, 0, 0)


def test_context_escaped_real_assignment_conflicts_still_fail() -> None:
    first = r"/vendor/lib64/libarc.ion\.so u:object_r:same_process_hal_file:s0"
    for conflicting in (
        r"/vendor/lib64/libarc\.ion\.so u:object_r:vendor_file:s0",
        r"/vendor/lib64/libarc\.ion\.so -- u:object_r:same_process_hal_file:s0",
    ):
        for tail in (
            conflicting + "\n",
            merger.CONTEXT_BEGIN_MARKER + "\n" + conflicting + "\n"
            + merger.CONTEXT_END_MARKER + "\n",
        ):
            try:
                merger.merge_contexts(first + "\n" + tail, "", "vendor_file_contexts")
            except merger.MergeError:
                pass
            else:
                raise AssertionError("Conflicting target assignments must fail")
        assert merger.merge_contexts(
            first + "\n", conflicting + "\n", "vendor_file_contexts"
        ) == (first + "\n", 0, 1, 0)


def test_property_implicit_prefix_deduplicates_without_losing_value_types() -> None:
    first = "persist.vendor.example u:object_r:example_prop:s0\n"
    explicit = first.rstrip() + " prefix\n"
    assert merger.merge_contexts(
        first + explicit, explicit, "vendor_property_contexts"
    ) == (first, 0, 0, 0)
    try:
        merger.merge_contexts(
            first + explicit.rstrip() + " int\n", "", "vendor_property_contexts"
        )
    except merger.MergeError:
        pass
    else:
        raise AssertionError("Property value types must remain part of assignments")


if __name__ == "__main__":
    test_context_escaped_assignments_deduplicate_across_blocks()
    test_context_escaped_source_keeps_first_spelling()
    test_context_escaped_real_assignment_conflicts_still_fail()
    test_property_implicit_prefix_deduplicates_without_losing_value_types()
    test_cil_merge_keeps_target_genfscon()
    test_cil_merge_rejects_incompatible_base_typeattr()
    test_cil_merge_preserves_additive_assignments()
    test_property_exact_and_prefix_are_distinct()
    test_fragments_preserve_existing_base_assignments()
    test_context_merge_keeps_target_service_label()
    test_context_merge_collapses_old_and_new_markers()
    test_context_merge_matches_escaped_path_spellings()
    test_context_normalization_places_managed_block_last()
    test_seapp_fallback_checks_domain_and_selector_conflicts()
    test_incompatible_cil_uses_existing_type_context_fallback()
    test_incompatible_fallback_ignores_patch_owned_types()
    test_directory_merge_writes_expected_files()
    test_policy_fragments_share_one_managed_block_and_expand_api()
    test_policy_fragment_rejects_unresolved_variable()
    test_policy_fragment_can_replace_legacy_provider_block()
    test_version_markers_are_required_and_must_match()
    print("selinux_merge tests passed")
