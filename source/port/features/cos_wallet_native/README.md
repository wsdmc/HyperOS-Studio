# OnePlus13 COS Wallet native review

Installable integration module for the current OnePlus13 HyperOS4 mixed tree. The plugin installer registers this module in a user-selected port checkout; it does not build or modify a ROM. Running the existing entry later patches the explicitly selected unpacked project.

## Inputs and build

- Base behavior: https://github.com/Maga-King/COS-WALLET-FIX at 2c2d5bb9acb1847d30bc98f401e8e4707acaa829 (MIT source; third-party binaries keep their original licenses).
- NEW FinShellWallet 5.50.9 / 550098 comes from the current ColorOS17 donor, newer than old5.44.9/544093. It was script-patched once; sources/FinShellWallet contains the reusable result. Its native libraries are extracted from this new APK on every integration run.
- Approved prepared HeytapHTMS, TasWallet, UPTsmService and EidService plus paired source metadata are under sources/prepared. The original LSP `oplus-fwk.jar` is also explicitly approved for unchanged reuse under sources/lsp.
- C17 Account Center CN_10.00.114_74460cb / 1000114 is prepared once and bundled under sources/prepared/my_stock. Its provider permission remains signature|privileged (0x12); the dynamic system privapp list grants the actual FinShell request. See account/README.md.
- The LSP framework JAR is installed unchanged at /system/framework/cos-wallet/oplus-fwk.jar, appended to FinShell's existing classloader from its prepared attach helper, matching upstream LSP addDexPath order and preserving wallet-owned classes. It is not added to bootclasspath and does not replace camera/other global oplus-fwk.jar files. The app helper and system-app usesNonSdkApi manifest declaration were prepared once; future ROM builds copy the finished APK and unchanged JAR.
- XMNfcNci, SecureElement, MITSMClient (Xiaomi Wallet), Settings, MiuiSystemUI, services.jar, framework.jar and miui-services.jar are decoded and script-patched from the selected current project on every run. All searches reject missing/ambiguous/unknown supported layouts. New helpers are compiled from source.
- Existing port tools/apk_patcher.sh, native_smali.py and partition_metadata.py remain authoritative. Original META-INF and Signing Block are retained; no new signing key or certificate is used. Retaining old signature material does not re-sign changed bytes; this relies on the existing port signature environment.
- JDK, port host_tools and Debian Python3 are required. Portable Kotlin compiler jars/licenses are included under nfc/toolchain. Android APK binaries are local-user inputs, not MIT redistributions.

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 prepare_review_tree.py --port "$PORT" --source "$CURRENT_PROJECT" --output "$FRESH_REVIEW_TREE"
python3 build.py --port "$PORT" --project "$FRESH_REVIEW_TREE" --config config/wallet_native.json --record "$FRESH_RECORD" --apply
```

Records must be fresh and outside the input project. No ready-session/cache shortcut is accepted for ROM code. install-plan.json, payload.json, per-carrier commands/anchors/diffs and build-result.json describe actual operations. No IMG is produced by this module.

## Integration and metadata

Installed order: existing native -> camera -> dolby -> wallet -> upstream-policy -> final policy. The plugin installer applies the wallet group/environment, bundle registry and final provider validation. It preserves camera/Dolby, current metadata tools and Maga workflow. Use the plugin install.py; do not overlay complete entry files onto newer local changes.

Wallet apps install in system/system/priv-app, EidService in system_ext/priv-app. Prepared directory UID/GID/mode/context fields are translated from source metadata; every copied file requires both source entries. New FinShell libraries and generated XML get explicit metadata. Current code carrier metadata is preserved. Both DNA_config (priority) and config profiles are resolved through tools.sh. Duplicates, unsafe paths/symlinks, missing metadata and conflicting ownership are rejected before installation. Known stale .fsv_meta/oat sidecars are enumerated and removed through the existing helpers together with metadata.

Runtime permissions XML is generated from actual selected APK requests and the current framework protection levels, respecting maxSdkVersion. The new FinShell is the sole dangerous OPLUS_COMPONENT_SAFE owner; current-ROM and payload APK declarations are checked each run. System-server runtime code grants only requested event permission and verifies AUTO_START10008 and FinShell SHOW_WHEN_LOCKED10020 names/constants.

EidService is reused byte-identical. Its original approved signer maps to platform in the old input. Only that certificate AND com.oplus.eid package get platform seinfo in current system_ext_mac_permissions, preserving current platform_app_36/hal_eid_client selection. No global certificate mapping, app-domain permissive or untrusted_app blanket allow is added. Current framework gets the exact Eid waitForDeclaredService compatibility path; real HAL wait/Binder remains.

## Validation and limits

Actual component DEX roundtrip/repeat tests, semantic corruption rejection, unrelated method preservation, joint selective-tree install and repeat-install tests are recorded in the review evidence directory. Policy provider emits five current-context NFC access rules to existing bundle/Maga. Direct additive compilation with the original Xiaomi secilc normal/debug succeeded using original -G -N: this is NOT neverallow verification, nor a new full six-source Maga integration run.

The native NFC bridge includes routing/cache/card selection/default role/tag preference callbacks and profile safeguards. Missing runtime accesscard/transit RF profiles abort RF writes and remain an unresolved provisioning dependency; no static source was found in current donor or related projects. C0 eSE routing is tied to upstream OnePlus13 evidence, not verified against hardware in this session. Device logs captured a login failure before Account Center was included. The corrected Account Center test2 passed the isolated on-device ART navigation check and was installed through ksud. The user subsequently reported apparent recovery; complete authentication, card issuance, bank/eID transactions and physical NFC operation remain unverified. No personal credentials were accessed.

Related-project investigation is in nfc/RELATED-PROJECTS.md. RMX5010 supplied a QAW/lockscreen lead confirmed in this current ROM. No public reproducible wallet implementation was found in inspected Ace3/uwuAOSP trees; private builds may differ.


## Revision 4 account correction

The fixed C17 Account Center APK adds three optional vendor API LinkageError fallbacks and the original com.oplus.permission.safe.ACCOUNTS declaration. Provider access remains protected; no authentication method is patched. Both event and account permissions require exactly one expected owner across the payload and unreplaced current ROM APKs. Account native libraries stay uncompressed in the APK and retain 16 KiB alignment. No LSP framework is added to its classloader.

Prepared metadata maps the Account Center directory and APK from my_stock into inner system priv-app. Existing metadata resolution and conflict rejection apply. Stale-code scanning accepts not-yet-installed prepared APKs, still rejects unsafe paths/types, and removes only enumerated siblings using existing tools together with metadata.

The revision 4 installer accepts reviewed revision 2 variants and revision 3. Text files must match their complete reviewed old bytes; the old revision 3 APK is reconstructed in memory from the current APK and a compressed XOR delta, then compared byte-for-byte. Unknown files and user edits abort all planned writes. No old APK backup, hash check or version-only overwrite is used. Parent orchestration was exercised on the existing selective fixture with eight previously verified carrier artifacts reused by the test harness; production builds have no reuse shortcut. Relative to revision 3, only the navigation and optional vibrator classes change in the prepared APK. LinkageError now returns false/null via separate handlers, keeping the original Exception logger's argument type valid. ART confirmed the navigation fallback; the user's apparent recovery is recorded as tentative feedback.

Deployed integration fixes are retained: existing disabled zero-byte APKs are skipped and recorded during permission-owner scanning, while empty generated APKs and non-empty corrupt archives fail. NFC still performs the real current-ROM patch each time; only when every rebuilt ZIP member equals the current input does it retain the original archive to avoid timestamp-only rewrites.
