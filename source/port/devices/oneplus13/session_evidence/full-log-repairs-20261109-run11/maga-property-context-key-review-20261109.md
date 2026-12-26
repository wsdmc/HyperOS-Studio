# Maga property-context key review ? 2026-11-09

The current Maga host **does not deduplicate property contexts by property name alone**. No change to the original Maga merger is warranted for the reported exact/prefix loss.

`Engine.java:268-272` uses the property name plus `|exact` or `|prefix`; a two-column legacy entry defaults to `|prefix`. Consequently `persist.vendor.disable_idle_fps ? exact bool` and `persist.vendor.disable_idle_fps ? prefix ?` have distinct keys, as do the corresponding `.threshold` entries.

The target/source merge (`Engine.java:296-336`), both `ContextPriority.resolve` passes (`ContextPriority.java:30,44`), and derivative precompiled context-cache updates (`Engine.java:342-360`) all use that same key. The source guard at line 333 rejects a second prefix spelling but expressly allows exact entries, so it cannot remove exact merely because a same-name prefix exists.

`policy_merge.py` copies the policy_tools tree to a temporary host (line 118), compiles its current Java source (line 127), then calls HostWorker (line 154) for ordered source stages. This review used the Windows exported source only; runtime source synchronization and builds remain the parent agent's responsibility.

Actual conflicts still follow original semantics. Equal name and match kind but unequal label/type is a real same-key conflict. Platform/device conflicts use original platform precedence; unresolved conflicts within a target side abort. A legacy two-column prefix and explicit `prefix` share a key but differ as normalized whole lines, so keeping both in the target can also abort. The module fix should keep one chosen prefix spelling while preserving a separate exact entry.

Source rows referring to missing types may be skipped and undefined-label derivative cache rows may be removed, with audit evidence. Those behaviors are separate from name-only deduplication. The bundled Xiaomi/C16/DNA property context references contain the idle-fps and threshold legacy prefix spellings, so the corrected module must preserve current exact entries alongside them.

No source/project edit, Java compilation, WSL command, APK/image operation, or device operation was performed.


## Follow-up: module property-context correction independently reviewed

Verdict: **PASS for the current registered two-column bundle scope**. The original Maga host conclusion above remains unchanged: its name plus exact/prefix key is correct, and no Java merger change is justified by this defect.

The exported correction was read in `common/fix_vendor_avc/apply.sh`, `patch_vendor_avc_policy.py`, and `test_patch_vendor_avc_policy.py`. `patch_property_contexts` keeps the legacy prefix when adding/relabeling an exact entry (Python lines 407-428), preserves the existing matching selector's value-type suffix (443-455), and still validates the required split-policy read contract before patching (373-390). Both `persist.vendor.disable_idle_fps` and `.threshold` retain distinct prefix and exact rows with the managed exact label `u:object_r:vendor_display_prop:s0`.

The new bundle helper (459-495) uses the existing shared merger's property selector key, validates target conflicts before overrides, overrides only the matching name and selector, and delegates deduplication and managed-block placement to the shared merger. `apply.sh:256-271` routes both vendor and ODM precompiled property outputs through this helper; idempotence verification uses the same route (274-286). Other context merge routes retain their prior implementation.

Strict validation was not weakened. The existing `--check` compares the computed required result with the original file and rejects missing or incorrectly labeled managed exact rows (Python 624-641); it does not write the input. The new loop validates both generated vendor/ODM property outputs before the first source-policy/context installation (`apply.sh:694-704`). Existing post-install checks for both outputs remain at lines 745-759.

Independent Windows verification executed five existing pure in-memory tests: selector/value-type preservation, proven split-policy label preservation, prefix/exact preservation through bundle merge and normalization, matching-selector-only override, and rejection of invalid/conflicting selectors. All five passed. Additional in-memory cases retained exact `bool` and `int` on the two idle-fps properties; removing either exact row or changing its label caused the required patch result to differ, confirming the unchanged strict-check predicate rejects both cases. No temporary test files, CLI subprocess tests, Java compilation, builds, WSL commands, APK/image/device operations, source edits, or project edits were performed in this follow-up. The implementer's reported full 20-test/ShellCheck pass and parent's targeted live upstream-policy run are separate evidence, not independently rerun or claimed here.

Scope note: the existing shell fragment parser and applied-fragment verifier still require two-column bundle rows (`apply.sh:179-208,220-248`), and the verifier counts property name alone. The helper's explicit exact/type unit coverage therefore does not establish arbitrary typed bundle support through the complete shell pipeline. Current registered two-column fragments that do not share these managed exact names fit this review scope; a future same-name prefix fragment plus retained exact, or a typed fragment, needs selector-aware shell validation before that wider capability can be claimed. This does not affect preserving the already-generated idle-fps exact rows while merging the currently used unrelated bundle fragments.
