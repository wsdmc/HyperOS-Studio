# Oplus physical display corners

This optional feature transfers the original hardware's physical screen radius
into the existing Xiaomi Android overlay that wins resource resolution. It
changes only `rounded_corner_radius`, `rounded_corner_radius_top`, and
`rounded_corner_radius_bottom`. It does not replace a whole hardware overlay.

The module is separate from status-bar padding because that feature targets
SystemUI content spacing. This feature targets Android's physical screen geometry
and must run after the device's last display-overlay installation.

## Composition inputs

Set these variables before `port_main.sh ... features/oplus_display_corners_native`:

| Variable | Meaning |
| --- | --- |
| `OPLUS_DISPLAY_CORNERS_SOURCE_OVERLAY` | Original hardware Android display overlay APK |
| `OPLUS_DISPLAY_CORNERS_SOURCE_FRAMEWORK` | Matching original hardware framework-res APK |
| `OPLUS_DISPLAY_CORNERS_TARGET_REL` | Existing overlay path relative to project |
| `OPLUS_DISPLAY_CORNERS_RECORD_DIR` | Optional persistent report directory |

For the current OnePlus 13 composition, the source files are
`OnePlus13-ColorOS17/my_product/overlay/android_framework_res_overlay.display.product.23821.apk`
and `OnePlus13-ColorOS17/system/system/framework/framework-res.apk`.
The target is `product/overlay/DevicesAndroidOverlay.apk`.
Device-specific paths and panel values are supplied by the composition, not
hardcoded in the feature.

To build a candidate without modifying a project:

```bash
bash features/oplus_display_corners_native/build.sh \
  source-overlay.apk source-framework-res.apk target-overlay.apk \
  output.apk report-directory
```

`patch.py` exposes `patch(source_decoded, framework_decoded, target_decoded,
report_directory)` and a read-only `plan(...)`.

## Source and update checks

The source and target must be static overlays targeting `android`. Radius
dimensions are located by XML resource type/name, independent of APK filename,
resource ID, or source XML filename. A missing, duplicated, qualified, referenced,
or non-pixel positive radius fails before decoded target changes. The hardware
framework provides the real default when its overlay omits top/bottom values.
Zero top/bottom selects the general radius exactly as Android does; nonzero
distinct source values are preserved. Custom per-display arrays and nonzero
individual-corner/adjustment overrides require explicit adaptation.

No DEX, application component, resource ID, versionCode, cutout, secondary display,
status-bar padding, DPI, FOD, or drawing asset is changed. Only `resources.arsc`
is selected from the build. The repository Apktool / ZIP entry contract /
zipalign / original Signing Block workflow is used; no new signature is made.
If aapt2 reports an existing private Android resource, only that reference is
qualified with `@*android:` in the temporary build XML. The original binary XML
remains in the candidate. Missing target APK is warned and skipped by `apply.sh`.

Before selecting `resources.arsc`, `tools/apk_resource_paths.py` preserves original
ZIP file references using the exact package, resource name, ID and configuration.
This handles Apktool directory normalization without moving or replacing image
assets. It requires every resulting file reference to exist; unknown or ambiguous
mapping fails. The same check runs on unchanged candidates. Resource values and
package chunks remain intact, including the three selected radius dimensions.

The target file already exists, so no metadata paths are added. `apply.sh`
resolves contexts/fsconfig with the tools.sh profile interfaces before installing,
and preserves owner, mode, capabilities and all metadata.

## Current evidence and limits

ColorOS17's display overlay contains **133px**. Its framework top/bottom defaults
are zero, so both effective radii are 133px. Xiaomi's higher-priority
DevicesAndroidOverlay contains 172px for all three resources; the current DSU
resource lookup and DisplayManager/WindowManager both confirmed 172px.

The actual Xiaomi framework implementation scales physical radii by
`min(currentWidth / maxPhysicalWidth, currentHeight / maxPhysicalHeight)`.
For 1440×3168 the result is 133px. At 1080×2376 the float window radius is 99.75px
and rounded WindowInsets radius is 100px. This is physical resolution scaling,
not a conversion using the UI DPI. Values remain 133px in resources for both
resolution modes; adding an xxhdpi override would double-apply scaling.

SystemUI gesture `CornerRadiusUtils` uses WindowInsets on this OS version.
Window clipping reads these framework dimensions and zero radius adjustments.
AOD/editor utility paths query Display/WindowInsets. Xiaomi ScreenDecorations
has `support_prop_round_corner=false`, `support_round_corner=false`, and the force
property was absent at capture.
Existing vendor hardware rounded-corner processing remains enabled. No evidence
requires enabling a second software mask. The `config_mainDisplayShape` string
is identical in the original OnePlus framework and target overlay, so it stays.

Build/resource/semantic tests do not establish visual parity. A runtime test
must confirm lookup is 133px, display/window report 133px at 2K (100px at 1080p),
and the user must check the previously flawed animation/corner.

Replacing a static RRO file alone does not invalidate existing in-process
resource and DisplayManager caches. Current services code verifies or recreates
idmap during overlay updates/user initialization. A system-server/zygote restart
after a tmpfs-backed DSU bind is expected to reinitialize that path; it must be
confirmed by the lookups above. Killing SystemUI alone is insufficient evidence.
The feature does not restart or write the phone.

## Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s features/oplus_display_corners_native -p 'test_*.py'
bash -n features/oplus_display_corners_native/build.sh
bash -n features/oplus_display_corners_native/apply.sh
shellcheck features/oplus_display_corners_native/{build,apply}.sh
```

Rebuilding with the candidate as target must take the unchanged path and produce
the same bytes. Rollback uses the user's existing image or rebuilds the previous
three recorded values; this feature creates no additional input/APK/image backups.
