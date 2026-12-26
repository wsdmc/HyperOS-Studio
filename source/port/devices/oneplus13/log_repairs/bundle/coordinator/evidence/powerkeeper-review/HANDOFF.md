# PowerKeeper independent review

Final verdict: APK-only integration is supported after the owner correction. The latest locator rejects all seven independent drift cases, accepts an equivalent physical-register spelling, and produces exactly the same real-current patch bytes as the two-round CLI evidence. Owner regression evidence `vendor-interfaces/evidence/touch-recognition-review.json` records 22 behavior/recognition, 9 entry and 7 verifier tests, all exit 0. This is a review verdict, not a registry mutation or device validation.

The final independent command was `wsl.exe -d Ubuntu-26.04 -u root -- python3 -B /mnt/e/MIO/OnePlus13-HyperOS4-work/research/merge-review-20261108/diagnostics/repairs-20261108/coordinator/evidence/powerkeeper-review/independent_review.py --expect-rejection`; exit 0. Results are in `independent-review.json`. It reads the actual current-source APK, prior-stage APK, installed fixture APK, actual two-round records, and first/fresh-reopened class evidence. All writes are within this review directory.

Owner corrected reachable success paths, exact null destinations, the original two catch types and diagnostics, normal entry into exception handlers, and physical p/v register definitions. Rechecking the actual Ubuntu before class yields bytes identical to the prior CLI-generated after class; both actual fresh reopened classes remain `already_applied` with no byte change. Therefore the prior real two-round build evidence is still applicable to this validation-only correction; no heavy re-run was required. These findings supersede the initial hold and historical accepted cases below.

## Reproduced semantic locator defect

Before the owner correction, `vendor-interfaces/perf-interfaces/module/touch_hidl.py:locate` checked that each HIDL null label existed and found a later textual const/return pair, without proving expected reachability. It required only a NoSuchElementException catch covering each call and did not validate the original RemoteException edge. The following historical counterexamples are now all rejected by the latest module.

Independent inputs derived from the actual Ubuntu first-round freshly decoded PowerKeeper class (`actual-ubuntu-before.smali`, copied only as review evidence) produced these results:

- `v2_null_skips_v1_fallback.smali`: changing the v2 null label from `:cond_2` to `:cond_3` skips the v1 lookup and returns unsupported despite a potentially available v1 service. Accepted as `applied`.
- `v2_success_returns_v1_by_jump.smali`: placing `goto :cond_2` before the v2 const/return makes a successful v2 lookup enter the v1 path. The later now-unreachable const/return still satisfies the textual check. Accepted as `applied`.
- `v2_remote_exception_handler_type_changed.smali`: replacing the first RemoteException catch with RuntimeException changes the original error path. Accepted as `applied`.
- `v2_null_jumps_to_fake_throw_handler.smali`: directing a normal null branch to the exception handler is also accepted. This last input is structurally invalid to ART and is secondary evidence for the missing control-flow admission check.
- `v1_interface_overwritten_through_physical_parameter_alias.smali`: this instance method has `.locals 3`, so `p0` aliases physical register `v3`. Inserting `const-string v3, "different.interface"` before the second HIDL invoke actually overwrites its fqName parameter, while textual reaching definitions for `p0` still see the old interface string. Accepted as `applied`; register alias normalization or explicit mixed-alias rejection is required.

Two null-condition inversions to `if-nez` were correctly rejected. No owner source or production file was modified. The owner thread `01a1b9ed-b948-7861-bad4-abcf53c14459` received the exact paths and targeted correction request. Suggested correction: bind each null target to its unique next fallback; validate reachable success const/return; preserve both original catch types and fallback edges; reject normal branches into move-exception handlers; normalize physical register aliases before reaching-definitions analysis. Unknown drift may fail clearly; broad compatibility work is unnecessary.

## Evidence accepted independently

- Current source is the coordinator-confirmed DSU pull, not recovered production or an old candidate.
- Actual current-source, prior-stage and installed fixture APKs have three distinct independent inodes.
- Original APK Signing Block is present and identical across all three stages, 4096 bytes. All three original META-INF members retain identical bytes. ZIP names/order are identical. Both the prior-stage and TouchFeature stages alter only `classes.dex`.
- Actual first-stage before/after and fresh reopen retain the unused prior-stage method. It demonstrates same-DEX coexistence, not real thermal feature composition. The fixture APK is unsuitable as a device candidate.
- Actual two public CLI rounds exit 0; first is `changed_verified`, second is `already_applied_verified`. The fixture checks and exact prefix generation cover 17 selected cache/profile/fsv paths, preserve other oat stems/framework/boot paths, and retain all archive/cache/metadata bytes on the unchanged second round.
- The entry completes carrier/metadata/output preflight before work publication; build and fresh reopen precede replace and exact cleanup. Shared tools provide atomic replacement and metadata updates. Current-source bytes are compared again before install.
- The generated helper uses transport transaction 3 plus listByInterface transaction 5 and the same fqName canGet capability. It creates no negative cache and does not call manager get or global list; null manager/query exceptions/unknown transport/visible legacy registration use the original lookup. Existing AIDL flow and diagnostic remain intact.
- `miui-framework.jar` remains held because current classpath enums 1/3 require an unresolved boot artifact lifecycle. No MiSys replacement or modification is involved.

ART acceptance, actual APK signing acceptance, runtime feature/CPU/log costs and a genuine thermal PowerKeeper composition remain untested. No ADB, ROM build, registry update, production mutation, checksum or image verification was performed.
