# SystemUI / framework UI log final offline review

**Result: passed offline candidate review; framework publication is held by the later bootclasspath addendum.** Public CLI combination and device validation remain coordinator-owned. Reviewer: gpt-6.1-sol / xhigh, 2026-11-08. Reviewed the owner-stable `module/patch_ui_logs.py`, its new `module/smali_contracts.py`, current archive/session/apply interfaces and owner evidence. This review made no source edits, rebuilds, production writes, ADB operations or IMG operations. See `INTEGRATION_ADDENDUM.md`: current boot artifacts exist and the environment declaration alone cannot satisfy publication safety.

The later incremental `SYSTEMUI_SELECTION_REVIEW.md` marks the explicit `module/apply_systemui.sh` entry ready for coordinator registration and public integration. Its 15 isolated selection/callback fixtures and static checks pass. Framework has a callable preflight/cleanup interface, but an actual cleanup implementation/result remains unverified and its publication hold continues.

## Final behavior and repaired guard gaps

The six View setters retain their capability-failure logs, RenderNode inputs/results, return branches, formatting and invalidation. Only their unchanged-result diagnostic Log.d calls use the no-output helper. The three AllInOneBase clock diagnostics retain formatting effects and use the existing default-false `persist.sysui.allinone_debug` field to control terminal Log calls. Rectangle failures and layout/animation calculations remain.

The final guard establishes the actual executable and physical register contract of owned helpers. Nonstatic, changed access/synchronization and Clock locals aliasing parameters fail. The legitimate reopened View `private static whitelist` header and equivalent `.registers` declarations pass. The View no-output helper can legally overwrite its unused parameter slot; zero locals alone is accepted for that helper.

AllInOneDebug now requires one accessible static boolean DEBUG_LOG declaration and proves the actual false-default property arguments, immediate result and final field assignment. Class-wide additional writes are rejected with zero, one or multiple spaces after the operand comma. The reviewer initially reproduced a compact-spacing write-count omission; the owner repaired it and added its negative test. The earlier failing evidence is retained as history, not the final state.

Actual View tag/message arguments are tied to the capability/RenderNode branches and complete known setter instruction flow. Clock state/ratio/frame messages are tied to their complete formatting slices, terminal argument order and current outline bodies. Branches or exceptions that enter the slices through unproven paths fail. These are narrow contracts over current input; unknown executable layouts fail rather than being guessed. Future arbitrary implementations are not guaranteed to be accepted.

## Independent validation

- `python -B coordinator/evidence/systemui-review/review_probes.py coordinator/evidence/systemui-review/final-probes-sol.json`: exit 0; 29 checks passed. Both safe reopened classes are text-idempotent; reverting their exact log targets in memory and transforming again retains the already-built target methods and helper instructions. A/B/C negative variants, the formerly unexecuted Clock overwritten-message variant, argument swaps, RenderNode inverted branch and legitimate register/hiddenapi forms were exercised.
- `python -B coordinator/evidence/systemui-review/edge_probes.py coordinator/evidence/systemui-review/final-edge-probes-revised-sol.json`: exit 0; current DEBUG_LOG/SystemUI positive and three normal/compact/multiple-space additional-writer rejections passed after the narrow owner fix. The full 29-check group was not unnecessarily repeated.
- Owner evidence reviewed: 37 helper/field checks, 87 argument/control-flow checks and the original 11 actual-smali checks all pass. Earlier safe build evidence reports exit 0 for both archives, fresh reopen idempotence, independent candidates/carriers and unchanged production input bytes/inodes/attributes. Existing 15 build safety fixtures and six isolated apply orchestration/preflight fixtures are retained.
- `guard-current-input-export.json`: seven owner-requested classes were exported from the existing safe reopened sessions, as ordinary files with direct byte equality. Their original DEX directories are preserved. No decode or build was performed for this review.
- Existing `wallet-preservation.json` remains valid: QuickAccessWalletController, WalletGesture entry/short-circuit flow and the WalletGesture class were previously compared against recovery-current fresh input and retained. No wallet check was repeated.

## Build and integration boundaries

The current wrapper creates exclusive ordinary candidates, rejects unsafe aliases/links/overlaps and checks input/candidate/original.archive independence before upstream finalize. The original repository APK toolchain and signature-material workflow remain. The old unsafe incident candidates remain invalid; recovery installation success is not log-patch deployment success.

Current apply performs preflight and all builds before publication, retains enclosing lifecycle through its subshell and avoids replacement/cache cleanup when changed.entries is empty. Its six fixtures trace compiler/publish operations; they do not establish a real public CLI combination. The new `smali_contracts.py` is a required sibling import and must travel with `patch_ui_logs.py` in integration/export.

No new build is needed for this guard-only revision: current inputs are still idempotent, and restored-original-call transformations retain the existing safe artifact method/helper instructions. Retain `artifacts-safe/framework.jar` and `artifacts-safe/MiuiSystemUI.apk` with their safe build evidence. Their valid offline evidence does not lift the later framework publication hold.

ART verification, bootclasspath/cache lifecycle in the real combination, lockscreen/layout/animation appearance, real FOD/wallet interaction, signature cryptographic validity, log rate and CPU impact remain unverified by this review. Framework continues to require the existing enclosing bootclasspath cleanup contract. The parent coordinator owns production integration and all device operations.
