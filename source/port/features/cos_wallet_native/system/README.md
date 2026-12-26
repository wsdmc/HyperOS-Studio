# COS Wallet system carrier review module

This isolated module turns current-ROM methods into native entry points for COS-WALLET-FIX behavior. It neither installs the candidates nor writes the production ROM. Integration owns file metadata and bundle/Maga policy registration.

Sources: Maga-King/COS-WALLET-FIX commit `2c2d5bb9acb1847d30bc98f401e8e4707acaa829` (`HookEntry.kt`, `WalletRuntimePermissions.kt`); the additional gesture problem is evidenced by KevinXu07/RMX5010_HyperOSFix and confirmed directly in this current ROM's MIUI/SystemUI methods. Exact related repository commit is in its Git metadata and the parent provenance report.

`build.py --port PORT --project PROJECT --output FRESH_DIRECTORY` builds each carrier from PROJECT on every run, compiles the Java helpers from source, patches unique semantic matches, and invokes the unchanged `tools/apk_patcher.sh` transaction. `build(port, project, output)` returns a relative-target → candidate-path mapping. The output directory must be new/empty. No archived DEX is an input. The original META-INF and Signing Block are retained, with the existing workflow's limitations; modified signed contents do not become cryptographically re-signed.

Carriers and changes:

- SecureElement: the access-rule wrapper is identified by its prototype and calls to APDU access and clone plus initial-channel field. The package manager checks the exact FinShell or TAS certificate bytes and Binder caller UID, then uses the ROM's existing privilege factory. Other callers retain stock ARA/ARF checks. Both signer DER files came from the original/new FinShell and explicitly approved TAS APKs, extracted without hashing. This remains the upstream broad-per-channel privilege for these two approved callers, not a change to on-card ARA-M rules.
- MITSMClient: only the NFC event service's semantically identified `startActivity` call is wrapped; RF_ON/TRANSACTION/SMART_SELECT_CARD intents targeting Mi TSM are suppressed. The dedicated shortcut Activity receives the upstream after-return redirect to FinShell CardPackageActivity with the lockscreen session flag.
- Settings: exact legacy payment fragment strings are mapped at three argument boundaries and all return paths of the existing starting-fragment selector. The current DefaultPaymentSettings class must exist. Unrelated strings and fragment access checks remain.
- services.jar: all normal returns from the unique AMS ready method call an idempotent listener installer. The installer reconciles at boot/unlock/relevant package changes, plus one delayed boot check. Current `OP_AUTO_START=10008` and `MIUIOP(10008)` are required; this is **autostart**, not background activity launch. FinShell alone receives the evidenced `OP_SHOW_WHEN_LOCKED=10020`, requiring exact field/name agreement. FinShell/TAS are granted OPLUS_COMPONENT_SAFE only if actually requested and declared by the parent integration.
- framework.jar: only `ServiceManager.waitForDeclaredService` gains a service-name and calling-process-package guard for `com.oplus.eid` + `vendor.oplus.hardware.eid.IEidDevice/default`, continuing to the real `waitForService`. The approved prepared EidService invokes this wrapper, so it can remain byte-identical. Missing HAL/Binder authorization still fails normally. AppOps constants are also checked in current framework every run.
- miui-services.jar and SystemUI: the current QAW gesture path requires a QuickAccessWalletService, which FinShell does not provide. A native guard launches the actual FinShell NFC consume Activity only when both Context user and current foreground user are owner 0 and FinShell holds WALLET and the component resolves. MIUI fold/transfer checks execute first. Failures, other roles and users retain stock behavior. No power-key timing is changed.

Semantic matching uses independent strings, invoked APIs, prototypes, field types, and local control-flow/register checks; zero/multiple or unknown layout rejects the candidate. Recognizers validate executable helper sequences on repeat runs; they do not use comments as markers. Runtime helpers contain no Xposed code and do not spoof card keys, TEE, credentials or server responses.

Validation status: seven real DEX roundtrips and repeat no-op checks passed; twelve ambiguity/corruption tests passed. See `validation.json`.

Validation entry points:

- `test_roundtrip.py --port PORT --first BUILD --output FRESH_TEST`: decode actual generated DEX, compare instruction/control-flow semantics, rerun patches and require no changed DEX entries and equal ZIP members.
- `COS_WALLET_TEST_BUILD=BUILD python3 test_semantic.py`: duplicated semantic targets, unknown strings, tampered operands/branches must reject.
- `check_preservation.py BUILD`: compares unrelated methods with the selected read-only current-ROM decode captured during research.

No live device, payment, account, eSE or cold-boot test has been run. The parent must supply OPLUS_COMPONENT_SAFE permission ownership and the exact package-scoped Eid signer seinfo mapping. `eid/signer.json` reports no current/C17 mapping; `eid/donor-signer.json` establishes the approved old source maps this exact signer to platform. Only com.oplus.eid should receive that mapping, never all packages signed by the certificate.
