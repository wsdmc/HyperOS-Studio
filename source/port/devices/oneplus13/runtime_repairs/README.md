# OnePlus 13 runtime repairs

`runtime_repairs.py` composes the existing device repairs. APK changes retain the
repository Apktool, selected ZIP entries, zipalign and original Signing Block
workflow. Runtime confirmation is recorded separately from offline builds.

## Status-bar content padding and built-in fingerprint animation resources

`patch_statusbar_padding.sh PORT TARGET OS3_SOURCE SESSION RECORD OFFICIAL_PATH_SOURCE`
copies only `rounded_corner_content_padding` from the archived OS3 DevicesOverlay.
The separate same-version `sources/hardware/DevicesOverlay-official.apk` is the
resource-name/ID/configuration to ZIP-path reference; it does not supply padding.

The previous script selected the rebuilt `resources.arsc` without accounting for
Apktool normalizing resource directories. In the affected DevicesOverlay, 150
fingerprint animation references pointed to `drawable-440dpi` while the original
720×720 frames still lived in `drawable-nxhdpi-v4`. Three wired-charge background
references similarly lost `-v4`. The base SystemUI intentionally has transparent
1×1 placeholders, and the device overlay supplies the real frames.

`tools/apk_resource_paths.py` now repairs only missing file references by exact
package, resource name, numeric ID and configuration, using paths that exist in
both the original container and the explicit reference APK. It only rewrites the
global string pool; all numeric values, resource IDs and package metadata remain.
All resource-file references must resolve after repair. Ambiguity or an unmatched
resource stops before the target is written; arbitrary directory substitution is
not used. The check also runs when padding already equals the requested value,
so existing broken 70px candidates are repaired on a repeated automated run.

No images, DEX, AndroidManifest or other ZIP members change. The existing APK path,
owner, mode and metadata remain. No new APK/image backup is created. To undo,
rebuild from the user's preserved sources with the earlier padding value; do not
restore the broken path mapping. The original source remains read-only.

Offline evidence: `session_evidence/runtime-feedback-20261104/fod-builtin-animation/`.
The current candidate repairs 153 paths with zero missing references, preserves
70px padding and is byte-identical on a second pass. Building from the official
overlay also succeeds. Phone animation playback still requires the main session's
hot update and user confirmation.


## Current-input refresh and missing-node transformations

The runtime JAR entry no longer replays the archived manual-refresh or
thermal-missing-node Smali diffs. It locates the current methods, receiver/data
registers, vote construction/storage calls and conversion guard destination.
Debug line numbers, original labels and DEX numbering are not patch inputs.
Scratch registers are reserved by tools/native_smali.py, preserving old parameter
slots; new calls use contiguous range operands.

Refresh updates sample the guarded user rate once, retain the current MIUI,
thermal and brightness paths, and use owned helpers for fixed physical/render
votes. Manual selection remains at priority 11; the old MIUI priority-24 vote is
cleared, and independent protection votes are retained. Both user-setting URIs
are observed and the existing decision callback recomputes them.

Thermal handling changes only the original error-log call and resets its
once-per-missing-node flag after a successfully parsed and closed sample.
FileNotFoundException with an ErrnoException/ENOENT cause is warned once;
other exceptions keep the original error log. The current parser, try/catch
regions, reader cleanup and invalid sentinel remain in place.

Already accepted legacy patches require the full guard/helper/call-site
contract, with the refresh branch checks also executed. Complete supported
legacy patches are retained without decoding an old carrier over current code;
partial or unsupported patches fail. Both class transformations and branch
checks complete before either decoded class is written.

Validation: test_runtime_semantic.py accepts OFFICIAL_DECODED ACCEPTED_DECODED
OUTPUT PORT. It exercises current and mutated line/label/register layouts,
.registers inputs, dynamic DEX owners, idempotence, missing anchors and
plan-before-write failure. Candidate Smali is assembled with the repository
Apktool's own builder; refresh and thermal helper paths are executed with
constrained Android fixtures. These are offline checks, not ART/phone or
new-release certification.
