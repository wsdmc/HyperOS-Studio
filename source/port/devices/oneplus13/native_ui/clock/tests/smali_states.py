#!/usr/bin/env python3
"""Exercise all three patch modes plus drift rejection against real smali specimens.

Supply a *patched* (preferably re-decoded) tree for each target. Only the required
classes are copied to throwaway dirs. Stock is reconstructed by dropping exactly
the patch instructions (the positive host test uses the pristine APK independently).
"""
import argparse
import contextlib
import io
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import patch_clock as patch


def run():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--aod", type=Path, required=True)
    cli.add_argument("--systemui", type=Path, required=True)
    args = cli.parse_args()
    checked = 0
    for target, source, descs in [
        ("aod", args.aod, [patch.WORKER, patch.VIEW, patch.CTRL, patch.HELPER]),
        ("systemui", args.systemui, [patch.EVAL, patch.UPDATE])
    ]:
        with tempfile.TemporaryDirectory(prefix="clock-drift-") as tmp:
            root = Path(tmp)
            paths = {}
            for desc in descs:
                file = patch.locate(patch.roots(source), desc)
                paths[desc] = root / "smali" / (desc[1:-1] + ".smali")
                paths[desc].parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, paths[desc])
            def invoke(*mode, good):
                nonlocal checked
                cmd = [sys.executable, "-B", patch.__file__, "--target", target, "--smali-root", str(root), *mode]
                out = subprocess.run(cmd, capture_output=True, text=True)
                if (out.returncode == 0) != good or "Traceback" in out.stderr:
                    raise AssertionError((cmd, out.returncode, out.stdout, out.stderr))
                checked += 1

            def changed(desc, old, new, check="--probe"):
                p = paths[desc]
                text = p.read_text()
                assert text.count(old) == 1, old
                p.write_text(text.replace(old, new))
                try:
                    invoke(check, good=False)
                finally:
                    p.write_text(text)

            invoke("--check", good=True)
            before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in paths.values()}
            invoke(good=True)
            assert before == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in paths.values()}
            checked += 1
            dupe_class = descs[0]
            double = root / "smali_classes4" / (dupe_class[1:-1] + ".smali")
            double.parent.mkdir(parents=True)
            shutil.copyfile(paths[dupe_class], double)
            invoke("--probe", good=False)
            double.unlink()
            if target == "aod":
                changed(patch.HELPER, '"hierarchy_check_small_screen"',
                        '"hierarchy_check_small_screen_with_notification"', "--check")
                changed(patch.HELPER, '"com.miui.aod:keyguardeditor"', '"com.miui.aod"', "--check")
                changed(patch.CTRL, ".field public final calculateWorkers:Ljava/util/Map;",
                        ".field private final calculateWorkers:Ljava/util/Map;")
                worker = paths[patch.WORKER]
                text = worker.read_text()
                before_inject = patch.method(text, patch.CHECK)[2]
                rows = patch.instructions(before_inject)
                i, = [i for i, (_, _, s) in enumerate(rows) if s.endswith(patch.HELPER + "->" + patch.AFTER)]
                without = before_inject[:rows[i][0]] + before_inject[rows[i+1][1]:]
                worker.write_text(text.replace(before_inject, without))
                invoke("--probe", good=False)  # orphan helper
                paths[patch.HELPER].unlink()
            else:
                ev = paths[patch.EVAL]
                text = ev.read_text()
                m = patch.method(text, patch.COUNT)
                b = m[2]
                rows = patch.instructions(b)
                first, tenth = rows[0], rows[9]
                # Remove the guard and label, leaving immediately following debug information irrelevant.
                ev.write_text(text[:m.start(2)] + b[:first[0]] + b[tenth[0]:] + text[m.end(2):])
                changed(patch.UPDATE, '"evaluate: missing depthBitmap, return true"',
                        '"evaluate: absent bitmap, behavior changed"')
                changed(patch.EVAL, "->alpha(I)I\n\n    move-result v6", "->red(I)I\n\n    move-result v6")
            invoke("--check", good=False)
            invoke("--probe", good=True)
            invoke(good=True)
            invoke("--check", good=True)
    print(f"{checked} patch-state and drift assertions passed")


if __name__ == "__main__":
    run()
