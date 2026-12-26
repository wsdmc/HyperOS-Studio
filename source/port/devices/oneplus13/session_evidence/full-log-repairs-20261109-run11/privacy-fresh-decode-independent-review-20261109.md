# Privacy fresh-decode independent review ? 2026-11-09

Status: **PASS** for the independent source review and final actual fresh-decode/privacy/sidebar coexistence acceptance. This is static host validation; runtime remains unverified. The separate full pipeline r9 is parent-owned work and is not claimed complete here.

The reviewer made no source/project changes, APK builds/decodes, digest calculations, image or device operations. Parent-owned results were inspected read-only; only this assigned report was written.

## Final actual acceptance

`privacy-coexistence-validation-result.json` records `passed`, with four commands all exiting zero, under `/root/oneplus13-hyperos4-work/audit-records/privacy-coexistence-20261109-094052`.

| Step | Evidence | Result |
|---|---|---|
| 1 | Persistent privacy invocation | Exit 0; all six exact-artifact reuse; 1.66 seconds |
| 2 | Current SecurityCenter sidebar semantic check | Exit 0; `patch.state=already_patched`, `publish_required=false`; 6.25 seconds |
| 3 | New empty registry with `--fresh-decode` for all six current APKs | Exit 0; six real current decode transactions; 291.57 seconds |
| 4 | Persistent privacy repeat | Exit 0; all six exact-artifact reuse; 1.70 seconds |

The independent reviewer inspected all six first and second `patch-result` records plus each verification under `fresh-registry/run-20261109-094101-3215-1794188461696375941`. Guard, SecurityCenter, SystemHelper, Analytics, MSA, and Installer each have `changed_entries=[]`, `method_evidence.source=current-apk`, `changed=false`, and `current_methods_verified=true`. Every same-session idempotence result also has no entries and uses `current-apk` evidence. Every verification has `status=static-contract-passed` and `original_signing_block_preserved=true`.

The sidebar remains `.method private W1(Ljava/util/List;)V` in `smali_classes3/tb/l0.smali`; it is already patched and requires no publication. Its runtime hidden-API behavior remains subject to device validation.

The persistent repeat registry uses recipe 5 and `already-patched-exact-artifact-match` for all six items, with `installed_profiles=[]`. The independent reviewer also compared every current target against its corresponding candidate byte-for-byte; all six are equal. This last step is the strict reuse optimization, not another forced fresh decode.

## Corrected defects independently checked

- Register aliases and opcode `const-string/jumbo` normalization retain class/method descriptors.
- Runtime annotation element names and annotated parameter ownership remain distinct; parameter debug names are ignored.
- Evidence fragments are read by field name, with schema/cardinality/continuity checked. Equal payloads retain current carrier text and return no-op.
- Legacy migration distinguishes all patched / zero patched / partial patched. New evidence replay runs do not try collecting absent legacy state files on a later registry repeat.
- Legal smali apostrophe escaping is accepted for original coroutine strings.
- Analytics conversion SQL is compared by its actual decoded string value against the existing two complete allowed predicates. The raw and fresh transform differed only in apostrophe spelling; no predicate, AND/OR, or filter was relaxed.

Pure in-memory checks passed: eight canonicalization cases, five evidence-carrier cases, three migration-selection cases, and builder exception restoration. The four main Python files passed Windows AST parsing.

## Additional independent method evidence

Read-only replay of the final Linux implementation passed for Installer (1 stage / 13 methods), Analytics (2 / 26), SystemHelper (1 / 28), and MSA (2 / 22). Guard and SecurityCenter replay were assigned to the implementation agent rather than independently rerun here.

Actual Installer method objects were used for additional in-memory checks: an altered target constant was rejected, a forged `after` record matching that alteration was rejected by semantic plan replay, an unrelated executable `nop` was preserved exactly, and 12 involved classes remapped to `smali_classes17` replayed successfully. No smali file was changed.

For the first failed fresh Analytics build, read-only comparison located `La/b/a/e/f0/f;->r()La/b/a/e/f0/x;`. Its old and fresh method differed only because baksmali escaped apostrophes in the SQL constant; complete canonical method representations were equal. Normalizing only that representation in a temporary method object made full Analytics replay pass (2 stages / 26 methods). The final exact decoded-string correction has subsequently passed the parent-owned real fresh-decode flow above.

## DEX capacity and remaining boundaries

Only the 112-byte `classes.dex` header of each current APK was read. The carrier adds fields and no methods. Field counts plus additional carrier fields are: Guard 22695 + 6, SecurityCenter 38108 + 5, SystemHelper 5899 + 2, Analytics 2209 + 3, MSA 38245 + 2, Installer 32751 + 2. Current type counts are also below the limit. SecurityCenter and Installer method counts are close to the method-reference limit, but this carrier adds no method reference.

The byte-equality optimization is accepted only under identical recipe number and complete recipe sources, with the current APK byte-equal to its corresponding verified candidate. `--fresh-decode` bypasses it, as used by final acceptance step 3.

A SecurityCenter generated completion helper relocated independently to a DEX different from its manager may conservatively fail file metadata comparison. This fails closed and does not overwrite code; arbitrary independent generated-helper DEX migration has not been certified. No claim of all future-version or runtime compatibility is made.
