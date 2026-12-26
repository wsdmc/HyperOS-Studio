#!/usr/bin/env python3
"""Run selected real DEX instructions on a host JVM with small Android stand-ins.

Inputs: rebuilt AOD/ SystemUI DEX, original SystemUI APK and the enjarify module
(Ubuntu's enjarify package). The helper is translated intact; only the isolated
pixel method is translated from each SystemUI sample, with no change to its body.
"""
import argparse
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from enjarify import parsedex
from enjarify.jvm import writeclass
from enjarify.jvm.optimization import options

EDITOR = "com/miui/keyguard/editor/utils/"
EVAL = "com/miui/clock/utils/avoid/DepthAvoidEvaluator"
COUNT = b"forEachCheckUnPixelInRect"
DESC = b"(Ljava/nio/IntBuffer;IIIIIIZZI)I"


def translate(data, name, method=None, rename=None):
    dex = parsedex.DexFile(data)
    cls, = [c for c in dex.classes if c.name == name.encode()]
    if method:
        cls.parseData()
        target, = [m for m in cls.data.methods if m.id.name == method and m.id.desc == DESC]
        cls.data.methods = [target]
        cls.data.fields = []
        if rename:
            cls.name = rename.encode()
    return writeclass.toClassFile(cls, options.NONE)


def original_dex(apk):
    with ZipFile(apk) as z:
        found = []
        for info in z.infolist():
            if info.filename.startswith("classes") and info.filename.endswith(".dex"):
                data = z.read(info)
                if any(c.name == EVAL.encode() for c in parsedex.DexFile(data).classes):
                    found.append(data)
    assert len(found) == 1
    return found[0]


def java(root, name, body):
    p = root / (name + ".java")
    p.parent.mkdir(parents=True, exist_ok=True)
    package = name.rpartition("/")[0].replace("/", ".")
    p.write_text("package " + package + ";\n" + body, encoding="utf8")
    return str(p)


TEST = r"""
import android.app.Application;
import android.graphics.Rect;
import android.util.Log;
import com.miui.keyguard.editor.edit.wallpaper.HierarchyImageView;
import com.miui.clock.utils.avoid.DepthAvoidEvaluator;
import com.miui.clock.utils.avoid.Stock;
import java.lang.ref.WeakReference;
import java.nio.IntBuffer;
import java.util.*;
public class ClockChecks {
    static int tests = 0;
    static void check(String which, boolean v) {
        if (!v) throw new AssertionError(which);
        ++tests;
    }
    static Boolean edit(CalculateWorker w, Boolean result) {
        return Op13ClockOverlap.afterCalculate(w, result);
    }
    static int run(boolean stock, int threshold) {
        IntBuffer buffer = IntBuffer.wrap(new int[]{-1, -1, -1, -1});
        return stock ? Stock.forEachCheckUnPixelInRect(buffer, 2,2,0,0,2,2,true,true,threshold)
                     : DepthAvoidEvaluator.forEachCheckUnPixelInRect(buffer,2,2,0,0,2,2,true,true,threshold);
    }
    public static void main(String[] ignored) {
        String editor = "com.miui.aod:keyguardeditor", ui = "com.android.systemui";
        Application.name = editor;
        HierarchyImageView view = new HierarchyImageView();
        HierarchyImageAvoidController ctl = new HierarchyImageAvoidController();
        CalculateWorker w = new CalculateWorker();
        Rect rect = new Rect();
        view.owner = ctl; w.checkRect = rect; w.hierarchyImageViewRef = new WeakReference<>(view);
        ctl.calculateWorker = w;
        check("preview", edit(w, false) == Boolean.TRUE);
        check("preview twice", edit(w, false) == Boolean.TRUE && Log.info == 1);
        check("null result", edit(w, null) == null);
        check("true result", edit(w, true) == Boolean.TRUE);
        Application.name = "com.miui.aod";
        check("main AOD process", edit(w, false) == Boolean.FALSE);
        Application.name = editor;
        rect.empty = true;
        check("empty rect", edit(w, false) == Boolean.FALSE); rect.empty = false;
        w.checkRect = null; check("missing rect", edit(w, false) == Boolean.FALSE); w.checkRect=rect;
        w.hierarchyImageViewRef = null; check("missing ref", edit(w, false) == Boolean.FALSE);
        w.hierarchyImageViewRef = new WeakReference<>(null); check("dead ref", edit(w, false) == Boolean.FALSE);
        w.hierarchyImageViewRef = new WeakReference<>(new Object()); check("wrong view", edit(w, false) == Boolean.FALSE);
        w.hierarchyImageViewRef = new WeakReference<>(view); view.owner = null;
        check("missing owner", edit(w, false) == Boolean.FALSE); view.owner = ctl;
        ctl.calculateWorker = null;
        check("no map", edit(w, false) == Boolean.FALSE);
        ctl.calculateWorkers = new HashMap<>();
        for(String id : Arrays.asList("small_screen", "small_screen_dual_clock", "large_screen_port",
                "large_screen_port_dual_clock", "large_screen_land", "large_screen_land_dual_clock")) {
            ctl.calculateWorkers.clear();
            ctl.calculateWorkers.put("hierarchy_check_" + id, w);
            check("template " + id, edit(w, false) == Boolean.TRUE);
        }
        check("template log only once", Log.info == 2);
        ctl.calculateWorkers.clear();
        ctl.calculateWorkers.put("hierarchy_check_small_screen", new CalculateWorker());
        for(String id : Arrays.asList("small_screen", "large_screen_port", "large_screen_land")) {
            ctl.calculateWorkers.put("hierarchy_check_" + id + "_with_notification", w);
            check("stock notification " + id, edit(w, false) == Boolean.FALSE);
        }
        ctl.calculateWorkers.put("hierarchy_check_small_screen_suffix", w);
        check("no prefix matches", edit(w, false) == Boolean.FALSE);
        ctl.calculateWorkers = new HashMap<>() {
            @Override public Object get(Object key) {throw new IllegalStateException();}
        };
        check("map failure", edit(w, false) == Boolean.FALSE && Log.warn == 1);
        view.broken = true;
        check("owner linkage failure", edit(w, false) == Boolean.FALSE && Log.warn == 2);
        Application.name = ui;
        for (int th : new int[]{1,2,3,4}) {
            check("stock nonzero baseline", run(true,th) > 0);
            check("positive threshold", run(false,th) == 0);
        }
        for (int th : new int[]{-3,0}) check("nonpositive stock",run(false,th)==run(true,th));
        Application.name = ui+":other";
        for (int th : new int[]{-3,0,1,2,3,4}) check("secondary SystemUI process",run(false,th)==run(true,th));
        System.out.println(tests + " host assertions passed; helper and pixel method loaded from rebuilt DEX");
    }
}
"""


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("aod-dex", "systemui-dex", "stock-systemui"):
        cli.add_argument("--" + k, required=True, type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix="clock-host-") as tmp:
        root = Path(tmp)
        jars = root / "methods.jar"
        with ZipFile(jars, "w") as jar:
            helper = EDITOR + "Op13ClockOverlap"
            stock = EVAL.rsplit("/", 1)[0] + "/Stock"
            jar.writestr(helper + ".class", translate(args.aod_dex.read_bytes(), helper))
            jar.writestr(EVAL + ".class", translate(args.systemui_dex.read_bytes(), EVAL, COUNT))
            jar.writestr(stock + ".class", translate(original_dex(args.stock_systemui), EVAL, COUNT, stock))
        fake = {
            "android/app/Application": "public class Application {public static String name;public static String getProcessName(){return name;}}",
            "android/graphics/Rect": "public class Rect {public boolean empty; public boolean isEmpty(){return empty;}}",
            "android/graphics/Color": "public class Color {public static int alpha(int x){return x>>>24;}}",
            "android/util/Log": "public class Log {public static int info,warn;public static int i(String t,String m){return ++info;} public static int w(String t,String m,Throwable x){return ++warn;}}",
            EDITOR + "CalculateWorker": "public class CalculateWorker {public android.graphics.Rect checkRect;public java.lang.ref.WeakReference<?> hierarchyImageViewRef;}",
            EDITOR + "HierarchyImageAvoidController": "public class HierarchyImageAvoidController {public CalculateWorker calculateWorker; public java.util.Map<String,Object> calculateWorkers;}",
            "com/miui/keyguard/editor/edit/wallpaper/HierarchyImageView": "import com.miui.keyguard.editor.utils.*;public class HierarchyImageView {public boolean broken; public HierarchyImageAvoidController owner;public HierarchyImageAvoidController getAvoidController(){if(broken)throw new NoClassDefFoundError();return owner;}}",
            "androidx/compose/foundation/text/CoreTextFieldKt$$ExternalSyntheticOutline0": "public class CoreTextFieldKt$$ExternalSyntheticOutline0 {public static int m(int a,int b,int c,int d){return (a-b)*c+d;}}",
            EDITOR + "ClockChecks": TEST
        }
        files = [java(root, key, body) for key, body in fake.items()]
        subprocess.run(["javac", "-cp", str(jars), "-d", str(root), *files], check=True)
        import os
        subprocess.run(["java", "-Xverify:all", "-cp", os.pathsep.join([str(root), str(jars)]),
                        (EDITOR + "ClockChecks").replace("/", ".")], check=True)


if __name__ == "__main__":
    main()
