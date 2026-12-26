# C17 Account Center preparation

The fixed input is C17 my_stock/priv-app/KeKeUserCenterAccount/KeKeUserCenterAccount.apk, package com.oplus.account, version CN_10.00.114_74460cb / 1000114. The finished candidate is included; normal ROM builds copy it without preparing it again.

The new wallet SDK selects com.oplus.account.provider.account.service.support. Device logs showed this provider absent and repeated legacy account error -202. The old wallet mobile-service account bridge is absent from both original and prepared 5.50.9.

Only three optional API fallbacks differ from the original C17 APK: unavailable OplusBuild returns the existing zero-version fallback; unavailable linearmotor and navigation APIs use existing null/false fallbacks. Revision 4 / KSU test2 gives LinkageError separate return handlers in the navigation and vibrator methods; their original Exception-only loggers remain unchanged. Sharing a handler in revision 3 caused ART to merge the caught type to Throwable and reject the navigation method. Exact before/after methods are in rules.json. Ambiguous classes or changed semantics fail before writes.

The manifest declares com.oplus.permission.safe.ACCOUNTS at the original C17 signature|privileged level from system_ext/framework/oplus-framework-res.apk. Provider and authentication checks remain. FinShell already requests this permission and receives it from the generated system privapp list. Account Center receives only permissions classified from its own requests and current framework. A duplicate or incompatible permission owner aborts integration.

Reproduce one-time preparation using the existing port tools:

~~~sh
export PYTHONDONTWRITEBYTECODE=1
python3 account/build.py --port /path/to/port \
  --source /path/to/C17/my_stock/priv-app/KeKeUserCenterAccount/KeKeUserCenterAccount.apk \
  --output /path/to/fresh-account-build
~~~

The wrapper executed successfully and uses tools/apk_patcher.sh and configured Apktool. Original META-INF and Signing Block are retained without a new signature; existing port signature compatibility remains required. The included APK is byte-identical to the corrected test2 build used for the on-device ART check.

Validation: all 22,378 classes preserved through DEX roundtrip; only classes.dex, classes2.dex and AndroidManifest.xml change; all other ZIP members and native libraries are identical. APK library entries remain stored and 16 KiB aligned. Repeat patch changes zero classes; drift and duplicates are rejected. See plugin tests/account.

Revision 4 changes exactly two classes relative to revision 3 / test1; 22,376 classes are unchanged. Only classes.dex and classes2.dex differ between those two prepared APKs. Manifest, resources, libraries, META-INF and Signing Block remain identical. The existing preparation wrapper was actually run again on the original donor for test2, with repeat/drift/duplicate tests passing.

On 2026-11-06 an isolated ART harness on the authorized DSU device reproduced test1's VerifyError (exit 1), then loaded test2 and invoked the navigation method successfully (false fallback, exit 0). The vibrator and version helper were class-loaded only. KSU test2 installation returned 0, and the user subsequently reported that it appeared usable and the transient card-switch issue had recovered. This is tentative user feedback, not a verified authentication/payment transaction. Evidence is in plugin tests/account/test2.

The tiny companion package remains omitted because no mandatory dependency was demonstrated. Authentication callback, card issuance, payments and physical NFC still need their own transaction-level verification.
