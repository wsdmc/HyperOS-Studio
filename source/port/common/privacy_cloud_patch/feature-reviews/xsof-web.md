# XSOF public-source callback findings

Research date: 2026-11-15. Scope: selected public source files and publicly published reverse-engineering evidence. This contribution does not patch an APK, restore a network path, change TrustService, or make a device/runtime observation.

## Conclusion for the current request

The reviewed public modules implement denial or service suppression. They do **not** establish a normal `device_trust` response body. Public SecurityCenter code establishes that integer callback code `0` is the success branch, but treats its string body as an opaque value. No reviewed firsthand consumer establishes that `{}` or an empty string carries a verified normal device state.

The parent subsequently clarified the authorized acceptance criterion: the local Hunter `SafetyDetectClient response success` result, using SecurityCenter's `device_trust` callback only. The parent's local evidence and requested `callback("", 0)` design are separate from this web research. This report neither claims to have inspected Hunter's screenshot/consumer nor claims hardware attestation success. The public evidence does not require restoring Guard/Trust or adding native modifications to deliver a local callback.

## Public hooks: exact behavior

| Project / pinned commit | Relevant source | Observed behavior |
| --- | --- | --- |
| Xposed-Modules-Repo/io.github.yunyizea.xsofprivacy / `da2240026ce5914a9cd87326f744074199bf5b70` | `PrivacyHook.java:131-137` | Calls `reply.invoke(callback,new Object[]{null,1017})`; the source calls 1017 the ACCESS_XSOF rejection code and logs `rejected:1017`. |
| Same revision | `CompatibilityResolver.java:54-57,130-148,170-177` | API targets are current, past, duration, and score (`Call API 004_*`); this is not a device_trust success implementation. The adaptive resolver follows the actual callback interface, whereas its known profile uses obfuscated `G2`. |
| yunyizea/xsof-privacy / `1cf9d7078d243d1e63284d3c2455ecb710daed50` | `PrivacyHook.java:103-108` | Older implementation also returns void and sends `(null,1017)`. |
| vivibibi30/hyperpguard / `70f854d638fad16b94eadd7354af42f37223416b` | `XsofHooks.java:53-70` | Hooks methods with a callback argument, resolves fixed `G2(String,int)`, sends `(null,1017)`, and skips the original. This broad denial is not a consumer-supported normal schema. |
| ReChronoRain/HyperCeiler / `0830c5875570e66ae576b9276b0e57033cb6601a` | `DisableMrm.java:41-57` | Selects a boolean method by `MiTrustService/statusEventHandle` and `try init mrmd Service`, then sets `false`. This currently reviewed hook is not a signed-result/body replacement, and is not evidence of a device_trust normal value. |
| yooma1/qufz / `db07a87addea04174b97acb4bf2a614e989e722a` | `module/src/com/eta/afb/MainHook.java:24-32,42-44,84-98`; `docs/REVERSING.md:163-174` | ColorOS PhoneManager analytics blocking. Its own reversing report says the examined phone has no Xiaomi XSOF implementation. Excluded as a Xiaomi protocol source. |

HyperCeiler issue 1772 was an open port request with no comments or linked implementation at the examined state. It cannot be used as proof that HyperCeiler already implements XSOF normal callbacks.

## Public SecurityCenter / TrustService evidence

All items in this section are from FAQQAQ/HyperOS4-XSOF-Analysis commit `66cd2ac27bf771032ae53c335c0a84fd50795e8b`. These are publicly published decompiled files, not an independent analysis of the user's current APK. The published SecurityCenter report identifies versionCode 40001365; the TrustService report identifies 1.2.260901, versionCode 12260901. Obfuscated names may differ from the local task.

1. `MiSafetyDetectService.java:68-75` routes `(String,int)` through `IMiSafetyDetectCallback.H2`. `h4` at lines 180-206 identifies `xsof_device_trust` / `Call API 001`, checks declared ACCESS_XSOF permission and actual caller-package equality, and queues request kind 10. Kind 11 is the separate risk-app path (lines 78-95). Changing an old dispatcher to invoke the risk-app manager is not equivalent to answering device_trust locally.
2. `no/j.java:295-324` obtains the TrustService string and classifies it: empty -> `(null,1001)`; containing `error_code` -> error parser; otherwise -> original string with code `0`. There is no normal/trust verdict schema validation in this wrapper. Its success log occurs before the emptiness/error checks, so the log text alone is weaker evidence than the eventual callback branch.
3. `no/j.java:340-351` parses `error_code` for failure; successful bodies remain opaque. `{}` would pass this wrapper's nonempty/non-error test, but that fact is insufficient to establish a normal device verdict in a consumer.
4. **Empty-string placement matters:** replacing the TrustService return string with `""` at the input to that wrapper leads to code 1001. A local `(empty string,0)` callback must be delivered at the intended local completion point, after required caller checks, rather than passed through the original TrustService result classifier.
5. `no/j.java:199-207,278-279` constructs the ordinary device request body from caller `package_name`, `version_code`, and `certificate_SHA256`, then invokes the Trust path. Those are caller identity fields, not demonstrated locally computed device trust verdict fields. This evidence does not show a pre-signing normal-state object to normalize.
6. TrustService `com/xiaomi/trustservice/j.java:25-47` resolves the calling PID to a real package, allows SecurityCenter or mitrusttest30, parses the JSON, invokes `IMrm.getStatusByAuth`, and returns the payload following a zero status byte. The HAL-produced success body is absent from this wrapper. Source omissions around the timed future are documented in the public report; the decompiled Java must not be treated as complete executable source.

Inference limited to the current task: a narrowly targeted local callback can satisfy a callback-success acceptance test without relying on the undocumented HAL body. This does not establish a signed normal device verdict, and the public modules' 1017 strategy must not be represented as the requested local success strategy. The parent owns the implementation and its authorization/check preservation review.

## Primary source URLs

Pinned source files are saved verbatim under `sources/`; `sources.json` records each repository, commit, path, raw URL, retrieval time, local file, and byte count. No hashes were computed.

- [Current XSOF Privacy callback](https://github.com/Xposed-Modules-Repo/io.github.yunyizea.xsofprivacy/blob/da2240026ce5914a9cd87326f744074199bf5b70/app/src/main/java/io/github/yunyizea/xsofprivacy/PrivacyHook.java#L131)
- [XSOF Privacy target resolver](https://github.com/Xposed-Modules-Repo/io.github.yunyizea.xsofprivacy/blob/da2240026ce5914a9cd87326f744074199bf5b70/app/src/main/java/io/github/yunyizea/xsofprivacy/CompatibilityResolver.java#L130)
- [Older XSOF Privacy callback](https://github.com/yunyizea/xsof-privacy/blob/1cf9d7078d243d1e63284d3c2455ecb710daed50/app/src/main/java/io/github/yunyizea/xsofprivacy/PrivacyHook.java#L103)
- [HyperPGuard callback](https://github.com/vivibibi30/hyperpguard/blob/70f854d638fad16b94eadd7354af42f37223416b/src/io/github/vivibibi30/hyperpguard/XsofHooks.java#L53)
- [HyperCeiler DisableMrm](https://github.com/ReChronoRain/HyperCeiler/blob/0830c5875570e66ae576b9276b0e57033cb6601a/library/libhook/src/main/java/com/sevtinge/hyperceiler/libhook/rules/trustservice/DisableMrm.java#L41)
- [HyperCeiler port request 1772](https://github.com/ReChronoRain/HyperCeiler/issues/1772)
- [SecurityCenter callback and API selection](https://github.com/FAQQAQ/HyperOS4-XSOF-Analysis/blob/66cd2ac27bf771032ae53c335c0a84fd50795e8b/evidence/com.miui.securitycenter/jadx/sources/com/xiaomi/security/xsof/MiSafetyDetectService.java#L180)
- [SecurityCenter TrustManager result classifier](https://github.com/FAQQAQ/HyperOS4-XSOF-Analysis/blob/66cd2ac27bf771032ae53c335c0a84fd50795e8b/evidence/com.miui.securitycenter/jadx/sources/no/j.java#L295)
- [TrustService genuine HAL wrapper](https://github.com/FAQQAQ/HyperOS4-XSOF-Analysis/blob/66cd2ac27bf771032ae53c335c0a84fd50795e8b/evidence/com.xiaomi.trustservice/jadx/sources/com/xiaomi/trustservice/j.java#L23)
- [qufz target and scope](https://github.com/yooma1/qufz/blob/db07a87addea04174b97acb4bf2a614e989e722a/docs/REVERSING.md#L163)

## Search boundaries and unresolved items

Searches covered GitHub repository/issue results for XSOF, MiSafetyDetect, MiSafetyDetectService, and IMiSafetyDetectCallback; complete path inventories for the selected repositories; and selected implementation files, linked validation notes, and published decompiled evidence. Filename absence alone was not treated as proof of no implementation.

The web tool returned empty results. GitHub REST code/tree API was rate-limited; GitHub public HTML, repository tree-list JSON, and pinned raw files were readable. grep.app returned 429, Google returned a redirect/interstitial, DuckDuckGo requested a challenge, and Baidu returned verification. Generic Bing responses were unrelated and not treated as evidence. No authentication, CAPTCHA solving, private access, or broad APK download was attempted.

No firsthand external consumer schema, documented normal verdict payload, or genuine success-body sample was found in this bounded search. Hunter's interpretation and the community sixth-version local artifact belong to the parent's separate local analysis. This report stops at the parent's request after the desired callback-only scope was settled.
