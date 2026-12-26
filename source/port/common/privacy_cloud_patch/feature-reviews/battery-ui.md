# Battery and Security UI contribution

Frozen review: 2026-11-15. This stage implements the requested display and limit changes in the current SecurityCenter APK. It does not edit ROM inputs or operate on a device.

## Integration files

Copy these paths from this contribution into the plugin at the same relative paths:

- `patch_security_battery_ui.py`
- `security_battery_ui_reviewed_contract.json`
- `templates/battery/org/oneplus13/port/securityui/BatteryPageDisplay*.smali` (four classes)

The source/license delivery also needs:

- `helpers-src/org/oneplus13/port/securityui/BatteryPageDisplay.java`
- `build_helpers.ps1`, `DisassembleHelpers.java`
- `COPYING.AGPL-3.0.txt`, `THIRD_PARTY_NOTICES.md`, this README
- `tests/BatterySampleTest.java`, `tests/test_security_battery_ui.py` as review/test source

Do not copy `source/`, `source-fixture/`, `test-work/`, `helper-build/`, or Python caches into the runtime plugin. The fixture is 29 focused source-derived class files, used only for host semantic tests.

Register `('patch_security_battery_ui', '.privacy-security-battery-ui-state.json', 'build')` in `fresh_evidence.STAGES['security']` and call `patch_security_battery_ui.apply(decoded)` during the security recipe. Include the Python module, immutable JSON contract and all four templates in recipe `source_files`; any change to these must invalidate cached output. The stage uses `fresh_evidence` for both same-directory reapplication and embedded DEX evidence replay, and declares every added method/helper in its state.

The reviewed contract is source evidence, not a learned pattern. Unknown APK instructions are rejected. Schema 2 explicitly requires `field_policy=literal-owner-name-type`; all 150 referenced field identities and declarations stay literal. A known class and a matching field type do not prove a field's identity or initialization. There is no production contract-refresh API or fallback that learns from an unrecognized APK.

## Behavior and preserved logic

Battery: retains temperature, cycle count, production/first-use and today's charge-count information rows. Adds design/full/remaining capacity, current, voltage/shutdown voltage and dual-cell power rows. Battery health is not recalculated. Values come only from readable local battery nodes; missing values display `--`, absent dates hide their rows. No battery node, setting, permission, SELinux rule or root service is changed. Sampling starts in page resume, stops and removes pending callbacks on pause/destroy, and quits its HandlerThread on startup or sample runtime failure.

The current APK exposes every helper API publicly: `TextPreference(Context)` and `setText(String)`; inherited AndroidX `setKey`, `setOrder`, `setTitle`, `setVisible`, `setSelectable`, `setIntent`; Miuix `setClickable` and `setTouchAnimationEnable`; page `findPreference`/`getContext`; category `addPreference`. Eleven inherited method bodies are exact witnesses, in addition to the constructor/text-setter graph. Framework and preference API identities are kept literal.

Linux standard `current_now`, `voltage_now`, `charge_now` use fixed division by 1000 even for low/zero values. Oplus design/full/remaining capacity and BCC fields retain upstream's documented units. Vendor `vbat_uv` is displayed in mV according to the upstream reader; this vendor-specific assumption is not inferred from the suffix. `charge_counter` is excluded because it may be a relative signed counter. No full-capacity-times-SOC reconstruction or fixed capacity default is used. BCC fields 6 and 11 are the two cell voltages, field 8 is negated current. Both voltages are required for power; a lone standard voltage does not establish pack topology.

Consent: only the ten-second wait of the semantically identified intercepted-permission page is removed. The original check-box state, actual checked-change/click listeners, result setter and cancel path remain. Both the returned countdown length and initial restored-count read are zeroed; the renderer also zeros stale counts. No auto-accept call is added. Other confirmation/authentication pages are unchanged.

Home score: only `TextView.setText` for a ScoreTextView nested inside the five semantically identified homepage content frames receives `100`. The actual score fields/getters, risk status text/colors, completion records and animation lifecycle remain. Each frame's `onFinishInflate` and initialization callees are witnessed: they obtain the score view with `findViewById` from an already-built descendant tree before first score assignment, so the parent-chain test works before window attachment. No global ScoreManager return value is replaced.

Sidebar: the six editor capacity gates and four pin-list/transition gates become 50. The application loader's existing numeric 10 values are user/profile IDs and remain exact; the reference modification of those IDs to 200 is intentionally excluded.

## Verification

The stage has 42 semantic roots, a complete reviewed graph of 130 methods and 150 field declarations, 11 public API bodies, 59 changes and 125 unchanged witnesses. It preserves original target allocation directives and operands except the requested constants/instructions; metadata, parameter aliases and branch-label naming may be equivalent. Unknown external owner/member names with the same prototype are rejected, as are added root/callee side effects, branch changes, register permutation, allocation changes and wide/range operand changes.

Run `./build_helpers.ps1` with JDK 17, Android API 37 stub jar, D8 and the user's existing `host_tools/apktool_3.0.3.jar`. The script compiles the supplied Java, runs D8, disassembles only generated helper DEX via that original Apktool's dexlib, and runs `BatterySampleTest`. It does not hash/sign any APK. Forty assertions pass against the shipped Sample reader using local synthetic node files, including missing/malformed, low/zero/negative, dual-cell and fallback cases.

Run `python -B tests/test_security_battery_ui.py` with the plugin support modules at `../../plugin` and the local focused fixture available. The test imports this contribution's implementation before the shared plugin. Twenty-five tests pass, including fresh embedded-evidence collect/write/read/replay after sidecar removal and DEX/label/debug migration; repeat application with no writes; stock v/p parameter alias equivalence; coherent discovered private-method rename; preserved consent/loader/score-init paths; and the adversarial mutations above. Known-owner missing/inherited methods retain the full literal reference, including owner and prototype; they do not acquire a reviewed role from class recognition alone. A class rename that also changes a referenced field owner or type now requires review, as does any field rename.

The field hardening regression includes retaining the stock coroutine state field, adding a same-type field, and redirecting the state read to it. A second case gives the new field an unreviewed writer. Both reject before writes. A complete check confirms all 150 field references remain literal. This conservatively closes the former first-reference field-alias gap without claiming complete field dataflow analysis. `field-hardening-validation.json` records that all 59 target outputs and 125 unchanged witnesses are identical to the earlier stage; the helper code, reader and runtime feature behavior did not change.

These are host implementation and semantic-evidence checks. Full APK assembly, signature-material preservation, max versionCode, prior privacy/completion compatibility and device UI behavior are parent integration responsibilities. No device runtime result is claimed here.
