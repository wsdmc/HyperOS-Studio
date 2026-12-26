# Battery page display source

`helpers-src/org/oneplus13/port/securityui/BatteryPageDisplay.java` adapts display ideas and node handling from Maga-King/OP13HyperOSFix, `app/src/main/java/local/mio/op13hyperosfix/MiChargeHooks.java`, specifically `SecurityBatteryPage` and `BatteryPageSample`, revision `9e0bb4eafcda3564de815778b55fce6cd99476e8` (reviewed 2026-11-15).

Upstream: https://github.com/Maga-King/OP13HyperOSFix

Upstream's license is GNU Affero General Public License version 3. The unmodified license text is included in `COPYING.AGPL-3.0.txt`. Preserve this attribution, license, modified Java source, generated smali source and build instructions together when distributing this contribution. This notice does not assert rights to the proprietary stock APK.

Changes in this adaptation: direct APK helper instead of Xposed hooks; reflection limited to reviewed public Preference APIs; one-second foreground page sampling with explicit pause/destroy cleanup; no health percentage recalculation and no remaining-time calculation; missing values remain unavailable; fixed Linux micro-unit conversion; remaining capacity uses only actual charge/remaining nodes; no fixed design capacity fallback; no relative charge-counter interpretation; dual-cell power requires both reviewed BCC voltages. Original consent listeners, actual risk score state and battery protection implementation are retained.

`patch_security_battery_ui.py`, its reviewed contract, generated homepage helper, tests and build scaffolding are included as source. The generated battery smali is derived from the modified Java above.

The stock-derived focused fixture is test evidence for local authorized review, not a replacement APK or a whole APK source snapshot. It need not be distributed in the public plugin package.
