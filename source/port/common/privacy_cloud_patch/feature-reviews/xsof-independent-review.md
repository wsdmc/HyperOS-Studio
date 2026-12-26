# Independent review of the local XSOF callback

Review date: 2026-11-15. Reviewer contribution: `contributions/xsof_web`.

Status: **no remaining blocker in the corrected frozen candidate**. Three blockers were found in the first frozen candidate and corrected before this conclusion. No production, fixture, original APK, or ROM file was modified by this reviewer. Probe variants exist only in an in-memory copy of the selected fixture. `probe_local_callback_contract.py` contains the reproductions.

Scope: the three deployment files in `contributions/xsof_protocol`: `patch_xsof.py`, `xsof_local_success.py`, and `xsof_local_success_reviewed_contract.json`. Shared `patch_profiles.py` and `fresh_evidence.py` were read to understand matching, canonicalization, and replay. Existing producer test results are supporting evidence, not a substitute for this review.

## Original frozen candidate: confirmed behavior

An independent read-only `make_plan(Tree(fixture-stock))` produced 41 changes. Comparing every change object, including original and replacement text, against `baseline-v1-plan.json` found exactly one different rule: `xsof_api_device_trust`. The remaining 40 change objects were identical.

The generated `MiSafetyDetectImpl.h4(String,String,int,IMiSafetyDetectCallback)` retained the stock register allocation and these branches:

1. `Binder.getCallingPid()` and the service bridge resolve the actual caller package through `miui.security.SecurityManager.getPackageNameByPid`.
2. The unchanged local permission gate reads the actual caller's requested permissions with `PackageManager.getPackageInfo(..., 0x1000)` and checks `com.xiaomi.security.permission.ACCESS_XSOF`. Failure still uses the original safe callback with null body and 1017.
3. The unchanged parser receives request type 10, reads `PACKAGE_NAME`, `APP_ID`, and `APP_KEY`, rejects empty fields/invalid JSON, and creates the device request subtype. Failed subtype validation still returns null body and 1006.
4. The actual package is compared with the request package using `TextUtils.equals`. Mismatch still returns null body and 1006.
5. The success branch assigns `const-string v0, ""`, `const/4 v1, 0x0`, invokes the original private safe callback with `p4`, then returns. Its callback helper retains the null check and catches `java.lang.Exception` around the Binder callback.

The replacement removes entry telemetry, the successful-entry log block, the Handler bridge/message, nonce and mode writes, task creation, and queue dispatch. It contains no Guard/Trust call, cloud authorization call, or event collection call. The local declaration/request/package checks are preserved; no claim is made that they are cloud authorization or a signed device verdict. The user's acceptance is the local callback success.

## Blockers reproduced before correction

### B1: Unproven field references normalized into the same role

`xsof_local_success.contract` assigned any referenced field whose owner was in the role set a sequential `field_N` name. Field identity and initialization/read-write relationships outside the selected methods were not bound.

Reproduction: add `.field final synthetic reviewProbe:Lcom/xiaomi/security/xsof/MiSafetyDetectService;` to `MiSafetyDetectImpl`; replace `a` reads with `reviewProbe` in the entry and permission gate only. Keep the original constructor assigning its service parameter to `a`.

Observed: `validate` accepted, normalized contracts were exactly equal, and `make_plan` produced 41 changes. The generated entry read `reviewProbe`, whose default value remained null. This is a behavior change, not a consistent field rename, and can break caller resolution. It violates the requirement to reject unknown behavior during automatic adaptation.

Requested correction: preserve literal field identity unless complete reviewed relationships prove its role; bind the outer-instance constructor. A blacklist of the reproduction's field name is insufficient.

### B2: Actual request getter dispatch not bound

The retained entry uses `invoke-virtual` on the base request's package getter. The contract included that base method but did not reject an overriding method in the concrete device request subtype.

Reproduction: add `public d()Ljava/lang/String;` to `co/i` (the device request class), returning a different constant package. The original base `co/a.d()` and all selected role bodies remain unchanged.

Observed: `validate` and `make_plan` accepted, with equal normalized contracts. At execution, the concrete subtype's override would replace the reviewed package getter result.

Requested correction: bind dynamic dispatch for the package getter on the exact device request class and reject an unreviewed override.

### B3: Class initialization outside the retained method contract

The retained parser is static, so first use may initialize its class before executing the reviewed method. The original contract did not bind the presence or body of that class initializer.

Reproduction: add `co/a.<clinit>()V` containing `invoke-static {}, Lunknown/Collector;->send()V` followed by return. The original parser and its constructors remain unchanged.

Observed: `validate` and `make_plan` accepted, with equal normalized contracts. The new initializer would run before the parser despite the intended no-collection success path.

Requested correction: bind class initialization for the retained local execution chain and its relevant local superclasses. Existing local service/Binder constructors and the preserved `onBind` are part of the review boundary as well.

## Correction review

The corrected deployment files were frozen with `xsof_local_success.VERSION = 2` and `patch_xsof.VERSION = 2`. This reviewer reran the independent probes after the freeze. All five were rejected before any write:

| Independent probe | Corrected result |
| --- | --- |
| B1: selected reads moved to the new same-type service field | Rejected: `Binder entry/permission gate must read the constructor-initialized Service field` |
| B2: new concrete request package-getter override | Rejected: `Device-trust request package getter has an unreviewed virtual override` |
| B3: new request-parser class initializer | Rejected by the fixed instructions/callees/fields contract |
| Existing Service class initializer receives an unknown call | Rejected by the fixed contract |
| Framework PID lookup replaced with a different same-prototype callee | Rejected by the fixed contract |

The final probe output is retained in `local-callback-probe-results.json`. A direct byte comparison at review completion confirmed that all three reviewed XSOF deployment files equal their current copies in `plugin/`; no hashes were computed.

The corrected source provides concrete checks rather than reproduction-specific exclusions:

- `xsof_local_success.py:94` binds the implementation constructor; lines 99-109 require the entry and permission gate to read the same service field initialized directly from that constructor's parameter.
- `xsof_local_success.py:214` collects referenced fields without assigning rename roles. Lines 233-235 preserve each complete field owner/name/type token; lines 249-255 preserve its complete declaration keyed by the literal identity. Unknown member references continue to return literally at line 238.
- `xsof_local_success.py:142` resolves the concrete request's virtual package getter to the reviewed base implementation. `dispatch_target` at line 163 walks the actual APK-local hierarchy with cycle and access checks.
- `xsof_local_success.py:153` adds present initializers to the method witnesses; `initialization_classes` at line 178 defines the retained local initialization scope; lines 256-258 also record absence explicitly. New initializers and changed initializer bodies therefore change the reviewed contract. The scope contains 10 APK-local classes, including the actual request classes and retained service/permission/logging chain.
- `patch_xsof.py:243` now records 33 unchanged method witnesses. The generated entry still ends with the direct empty-string/code-zero safe callback at `xsof_local_success.py:304`.

This reviewer independently loaded the complete original source tree and ran `make_plan` read-only after the correction: **33,002 classes, 209,448 methods, 41 changes, 34 reviewed roles, and 33 witnesses**. The run completed in 16.86 seconds. Comparing all 41 change objects with `baseline-v1-plan.json` again found **only `xsof_api_device_trust` different; the other 40 were identical**. The generated entry still contains the local permission, request-type, and actual-package checks described above, followed by the single `("", 0)` callback and return.

Producer evidence was also refreshed after correction: `test-results.json` reports 36 passing tests, and `full-source-validation.json` now reports 33 witnesses with the preceding security and OneTrack stages applied in memory, no overlap, and only the device-trust plan change. These producer checks are distinguished from the independent probes and complete-source plan run above.

## Requested narrow follow-up: battery UI field normalization

At the parent's request, this reviewer also read the frozen `contributions/battery_ui/patch_security_battery_ui.py` and `security_battery_ui_reviewed_contract.json`, limited to the same field-identity issue.

`reviewed_graph` at lines 265-267 retains each field token verbatim; lines 283-288 retain the full declaration under its literal identity. `build` at lines 353-356 requires contract schema 2 and `field_policy = literal-owner-name-type`, then compares the complete graph. No same-type field renaming branch remains in that normalization path.

Independent in-memory checks confirmed **all 150 reviewed field identities remain literally present in the normalized method graph and exactly match the field-declaration key set**. The unmodified fixture still produces 59 changes and 125 witnesses. Two concrete variants were rejected: changing a selected sidebar integer field read/write to a new same-type uninitialized field, and the same replacement with a newly added unreviewed writer method. Both fail the instruction/call/branch/allocation contract. No blocker remains from this narrow follow-up; other battery functionality was not re-audited here.

## Limits

This is static host-side review of the selected local chain. It does not claim Android Binder execution, a Hunter run, HAL execution, cloud authorization, hardware attestation success, or complete coverage of all ROM/native/reflection behavior. The first candidate's 28 passing producer tests did not cover the three independently reproduced gaps; the corrected producer suite reports 36 passing tests. The report preserves that history rather than representing the first candidate as having passed this review.
