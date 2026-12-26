# Native NFC review module

This module converts the NFC scope of Maga-King/COS-WALLET-FIX commit `2c2d5bb9acb1847d30bc98f401e8e4707acaa829` (MIT) into ROM-owned code. Current `system/system/app/XMNfcNci/XMNfcNci.apk` is decoded, semantically patched, and rebuilt on every build. No old application/framework DEX is inserted. The newly compiled Kotlin bridge and the reachable Kotlin library classes are privately repackaged by R8. There is no Xposed API/runtime dependency.

## Build API

`build.py:build(port, project, output)` returns `{target_relative_path: candidate_absolute_path}`. Output must be a fresh directory outside the project. CLI:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 module/nfc/build.py \
  --port /root/oneplus13-hyperos4-work/port \
  --project /root/oneplus13-hyperos4-work/project \
  --output /path/to/fresh/nfc-record
```

The source ROM and shared port tools are read-only. `manifest.json`, `commands.json`, logs, semantic contract and diffs are written under the output. Actual installer/metadata and SELinux bundle/Maga ownership remain with the parent integration. No standalone service, APK signing key, APEX replacement, global property change, device command or IMG build is used.

The build uses existing `tools/apk_patcher.sh`, original META-INF and original Signing Block reinsertion. As in the repository workflow, preserving signing material is not a claim that edited DEX passes original cryptographic content verification. The ROM's existing signature environment is a prerequisite.

## Implemented scope

- N01–N06: all current Java callsites of the existing JNI route getters translate `01` to `C0`, retaining original ISO/off-host/F values. JNI names/ABI are untouched.
- N08/N12–N15: routing singleton and consumer capture, eSE map/cached-array repair, default ISO/off-host alignment and preserved F route. In this current release R8 inlines AidRoutingManager construction/configureRouting. The patch anchors its live manager access within RegisteredAidCache.updateRoutingLocked, using the configureRouting log strings plus type/field/call evidence.
- N07/N09–N11: the legacy prefs/getter/recover methods are absent from the current release. Current callsites, constructor, overwrite method and inlined configuration path cover the corresponding current lifecycle; absent legacy names are not fabricated.
- N16/N17: normalize both ApduServiceInfo constructor callsites and nine getter callsites inside NFC. `framework-nfc.jar` is unchanged; these behaviors stay NFC-process-local as in the upstream scope.
- N19: Application.onCreate after normal exit installs the protected card bridge only after real service context/handler initialization. N18's early empty A17 constructor does not install a second bridge.
- N20: preserve stock chooser result; only a failed internal TechListChooser Intent gets the stock rootIntent fallback. NDEF/AAR choices remain stock.
- N21–N24: stock service/role/user callbacks and successful owner-user tag preferences post into the event-driven policy.
- Upstream FixedWalletPolicy: owner-user WALLET role/payment/off-host/tag preferences; finite correction budget; no polling.
- Upstream selected-card dynamic AID registration, routing queue/commit/rebuild sequencing, eID switch notification, RF snapshot/profile/DH85/A11B behavior. Privileged APIs are reflected using unique overload resolution, not runtime hooking.

## Preflight and safety changes

Build requires unique target prototypes plus semantic method strings, calls and fields. The current handler's packed-switch is traversed to prove ISO route message **22** reaches DeviceHost.setIsoDepProtocolRoute. The complete routing/RF API contract, current default-payment/off-host/AID/tag API signatures, and inlined configureRouting anchor must match before any source file is changed. Runtime checks the routing/RF method set before registering the bridge. The NXP profile path additionally checks the actual Binder descriptor before transaction 3.

Upstream could continue SAK/DH85 mutation after a missing/rejected RF profile and subsequently report applied. Here both the original transit snapshot and selected access-card profile must exist, and profile application must succeed, before DH85/A11B mutation. Failure is logged and the RF state is not called active. This does not invent profiles or prove physical transactions. Existing upstream best-effort restore limitations remain; it is not an atomic controller transaction.

The fixed NFCEE `C0` is the upstream OnePlus13/SN220T hardware assumption, not a new live probe. Parent integration must retain the donor NXP HAL/config and permission/SELinux prerequisites. Required selected-card broadcast permission: `oplus.permission.OPLUS_COMPONENT_SAFE` granted to the approved wallet clients. The bridge does not define/grant this permission itself.

## RF-profile dependency

Runtime reads `/data/vendor/nfc/libnfc-nxpTransit.conf` (fallback `/data/nfc/...`) and `/data/vendor/nfc/libnfc_accesscard[_indexN]_config.conf`. Upstream reads these only and does not generate them. They were not found in static current project or current C17 filesystem. This module deliberately does not create unknown RF configuration. Wallet/ColorOS runtime provisioning and actual hardware operation remain to be established by later authorized device testing. Missing files leave access-card RF activation unavailable and logged.

## Validation

- Actual new current-ROM APK built through repository toolchain, exit 0.
- Re-decode → script patch → rebuild: **all 1184 ZIP members equal**, including rebuilt DEX and untouched resources/signature members (`build/final-roundtrip/roundtrip.json`).
- Same decoded-session second patch: no source changes.
- Nine semantic tests pass: duplicate/missing anchor or API rejection, partial callback rejection, comment immunity, private payload and real roundtrip contract.
- Firmware JNI/RF API, message CFG and application target contracts are in `build/final-audit/contract.json`.
- Device startup, service permissions, controller routing, card provisioning and physical terminal behavior are not validated offline.

To repeat the full roundtrip: `python3 verify_roundtrip.py <first-build-dir> <fresh-roundtrip-dir> --port <port>`.

## Review artifacts

`build/final/XMNfcNci.apk` is the current candidate, not a reusable code input for later ROM runs. `src/`, `generate_sources.py`, source fragments and `SOURCE-CHANGES.patch` record the native conversion. `build.py` is the integration entry; `patch.py` always operates on freshly decoded current-ROM code. `verify_roundtrip.py` and `test_patch.py` retain the validation procedure.

## Portable source and compiler inputs

`upstream-src/` contains only the two required upstream Kotlin text files, their MIT LICENSE and commit provenance. `COS_WALLET_NFC_UPSTREAM` may explicitly override this directory. Runtime generation no longer depends on another checkout's relative layout.

`toolchain/` contains seven host-side compiler dependency JARs (~63 MB): Kotlin compiler/stdlib/script-runtime/daemon 2.2.10, JetBrains annotations 13.0, kotlinx.coroutines JVM 1.8.0, Kotlin reflect 1.6.10. Coordinates, original Maven URLs, byte counts and license-file locations are recorded in `toolchain/manifest.json`; Apache-2.0 licenses and Kotlin NOTICE are included. `COS_WALLET_KOTLIN_TOOLS` may point to a directory with the same explicit manifest. No Gradle cache path or network download is required during a build. These are compiler tools, not prepared ROM/application DEX. The parent-supplied `--port` selects the existing Android SDK/d8/apktool/signing toolchain via `COS_WALLET_PORT`.

A fresh helper compile from these portable inputs succeeded and produced identical DEX content to the validated final helper (`build/portable-toolchain.json`).

## Strict guard review

The repeat-run checker was tightened after review. `semantic_guards.py` requires the single inlined aidReady call immediately after the live manager read and before its getClass call, with the same register and exact prototype. Both parsedApdu sites require the current constructor ABI and adjacent call using the constructed object. Nine offHost sites are counted across their supported owner/method layouts (original + patched), checked for exact opcode/prototype/argument arity/result adjacency, and traced back to a typed ApduServiceInfo cast/field. Missing, extra, moved or corrupt guards reject before `record` or helper installation. Callback argument captures, call ranges and result/return flows are also checked. Comments cannot supply semantic anchors.

Twenty tests now pass, including 11 corruption/mutation tests. A fresh current-ROM `build/strict-final` and `build/strict-roundtrip` passed with all 1184 ZIP member contents equal. The original final candidate and stricter-build candidate also have equal member contents: this is validation hardening, not changed runtime behavior.

## Additive policy compiler validation

The current full normal/debug CIL inputs plus the parent wallet-policy fragment compiled successfully with original Xiaomi secilc (both exit 0). Existing managed fragments remain present because inputs were read directly and the wallet fragment was passed additively. `policy-validation/actual2/report.json` contains complete commands and provenance; `policy-validation/README.md` records limitations. Flags remain original Maga `-G -N`, therefore neverallow was not verified. No production/review policy was written.
