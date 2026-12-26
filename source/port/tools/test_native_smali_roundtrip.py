"""Assemble current full classes, decode them again, then rerun native transforms."""
from pathlib import Path
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import zipfile

sys.dont_write_bytecode = True
PORT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PORT / "tools"))
from native_smali import class_file, edit_method, methods, one

FILES = {
    "Settings": [
        "com/android/settings/haptic/widget/HapticGridView.smali",
        "com/android/settings/haptic/HapticDemoVideoPreference.smali",
        "com/android/settings/sound/HapticSeekBarPreference.smali",
        "com/android/settings/sound/HapticMiddleEnabledSeekBarPreference.smali",
    ],
    "services": [
        "com/android/server/vibrator/VibrationSettings.smali",
        "com/android/server/vibrator/VibrationScaler.smali",
        "com/android/server/vibrator/HapticFeedbackVibrationProvider.smali",
    ],
    "miui-framework": ["miui/util/HapticFeedbackUtil.smali"],
    "SystemUI": [
        "com/miui/systemui/functions/HapticFeedBackImpl.smali",
        "com/miui/keyguard/biometrics/fod/MiuiGxzwManager.smali",
        "com/miui/keyguard/biometrics/fod/MiuiGxzwQuickOpenView$1.smali",
    ],
}
ASSEMBLER = """import java.io.File;
import java.nio.file.*;
import brut.androlib.smali.SmaliBuilder;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.writer.builder.DexBuilder;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;
public class Assemble {
 public static void main(String[] args) throws Exception {
  DexBuilder dex = new DexBuilder(new Opcodes(34));
  SmaliBuilder assembler = new SmaliBuilder(34);
  try (var files = Files.walk(Path.of(args[0]))) {
   for (Path file : files.filter(p -> p.toString().endsWith(".smali")).sorted().toList()) {
    if (!assembler.buildFile(file.toFile(), dex)) throw new RuntimeException("Failed " + file);
   }
  }
  dex.writeTo(new FileDataStore(new File(args[1])));
 }
}
"""


def module(name, relative):
    spec = importlib.util.spec_from_file_location(name, PORT / relative)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accepted", type=Path, required=True, help="Existing eight-carrier sessions")
    parser.add_argument("--current-settings", type=Path, required=True, help="Current APK's decoded directory")
    parser.add_argument("--record", type=Path, required=True, help="Fresh test-only output directory")
    args = parser.parse_args()
    if args.record.exists():
        parser.error("Use a fresh record directory")
    args.record.mkdir(parents=True)
    jar = PORT / "host_tools/apktool_3.0.3.jar"
    commands = []
    log = (args.record / "assembly.log").open("w")
    def run(command):
        commands.append(list(map(str, command)))
        subprocess.run(commands[-1], check=True, stdout=log, stderr=subprocess.STDOUT)
    (args.record / "Assemble.java").write_text(ASSEMBLER)
    run(["javac", "-cp", jar, args.record / "Assemble.java"])

    face = module("face_roundtrip", "common/fix_face_unlock/patch.py")
    fod = module("fod_roundtrip", "features/oplus_fod_native/patch.py")
    haptic = module("haptic_roundtrip", "features/oplus_mi_haptics/patch_runtime.py")
    slider = module("slider_roundtrip", "features/oplus_mi_haptics/patch_slider_preview.py")
    haptic.install_helpers = lambda *unused: None  # Helper APK loading is tested by the full carrier build.
    source = args.record / "source"
    decoded = source / "decoded"
    for carrier, suffixes in FILES.items():
        for suffix in suffixes:
            original = class_file(args.accepted / carrier / "session/decoded", suffix)
            target = decoded / "smali" / suffix
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(original.read_text())
    for original in face.locate(args.current_settings):
        suffix = original.relative_to(args.current_settings).parts[1:]
        target = decoded / "smali" / Path(*suffix)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(original.read_text())

    def roundtrip(session, label):
        destination = args.record / label
        destination.mkdir()
        run(["java", "-Xmx2g", "-cp", str(args.record) + ":" + str(jar),
             "Assemble", session / "decoded/smali", destination / "classes.dex"])
        with zipfile.ZipFile(destination / "input.jar", "w") as archive:
            archive.write(destination / "classes.dex", "classes.dex")
        run(["java", "-Xmx2g", "-jar", jar, "d", "-f", "-r", "-o",
             destination / "decoded", destination / "input.jar"])
        return destination

    report = args.record / "patches"
    def patch_all(session):
        haptic.patch_settings(session, None, report)
        haptic.patch_services(session, None, report)
        haptic.patch_systemui(session, None, report)
        haptic.patch_miui_framework(session, report)
        slider.patch(session, report)
        face.patch(session, report)
        target = class_file(session / "decoded", FILES["SystemUI"][-1])
        before = target.read_text()
        after = edit_method(before, "run()V", fod.patch_quick_body)
        fod.record(session, target, before, after, report)

    # First encode/decode installed inline patches so text labels cannot help.
    legacy = roundtrip(source, "legacy")
    patch_all(legacy)
    # New allocation/helper output must itself survive another complete DEX cycle.
    current = roundtrip(legacy, "current")
    changes = []
    def unchanged(session, path, before, after, report):
        if before != after:
            raise AssertionError("Repeated patch changed " + str(path))
        changes.append(path.name)
    for patcher in (haptic, slider, face, fod):
        patcher.record = unchanged
    patch_all(current)
    # Damaged owned instructions must be rejected, not treated as installed.
    failures = []
    def reject(label, function):
        try:
            function()
        except (ValueError, RuntimeError):
            failures.append(label)
        else:
            raise AssertionError("Damaged patch was accepted: " + label)
    d = current / "decoded"
    quick = one(methods(class_file(d, FILES["SystemUI"][-1]).read_text(), "run()V"), "quick").group()
    reject("FOD inverted guard", lambda: fod.patch_quick_body(re.sub(
        r"(move-result v\d+\s+)if-nez", r"\1if-eqz", quick, count=1)))
    manager = class_file(d, FILES["SystemUI"][1]).read_text()
    auth = one(methods(manager, "dealCallback(I)V"), "auth").group()
    reject("authentication event changed", lambda: haptic.authenticated(auth.replace(", 0x67", ", 0x68")))
    seek = class_file(d, FILES["Settings"][2]).read_text()
    reject("slider interval changed", lambda: slider.patch_class(seek.replace(", 0x20", ", 0x21")))
    scene = one(methods(class_file(d, FILES["SystemUI"][0]).read_text(),
                        "extExtHapticFeedback(IILjava/lang/String;ILandroid/os/Handler;)V"), "scene").group()
    reject("scene result gate changed", lambda: haptic.patch_scene_body(re.sub(
        r"(move-result v\d+\s+)if-eqz", r"\1if-nez", scene, count=1)))
    # Fixed input prefix checks must preserve every packed-switch destination.
    provider = class_file(d, FILES["services"][2])
    text = provider.read_text()
    method = one(methods(text, "getVibrationForHapticFeedback(I)Landroid/os/VibrationEffect;"), "provider").group()
    match = one(re.finditer(r"\.packed-switch 0x0\n(.*?)\.end packed-switch", method, re.S), "effect table")
    items = re.findall(r":[\w$]+", match[1])
    damaged = method[:match.start(1)] + match[1].replace(items[0], items[-1], 1) + method[match.end(1):]
    original_inject = haptic.inject
    def check_table(body, marker, code):
        return original_inject(damaged if marker == ":oplus_feedback_original" else body, marker, code)
    haptic.inject = check_table
    reject("effect table destination changed", lambda: haptic.patch_services(current, None, report))
    haptic.inject = original_inject
    result = {
        "full_classes_assembled_twice": 13,
        "repeated_targets_unchanged": changes,
        "damaged_owned_variants_rejected": failures,
        "commands": commands,
        "project_modified": False, "device_test": False,
    }
    (args.record / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    log.close()
    print(json.dumps({key: value for key, value in result.items() if key != "commands"}, indent=2))


if __name__ == "__main__":
    main()
