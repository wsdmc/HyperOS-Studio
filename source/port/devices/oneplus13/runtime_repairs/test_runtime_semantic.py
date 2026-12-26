#!/usr/bin/env python3
"""Exercise current-input runtime transforms, layout mutations and atomic failure."""
from pathlib import Path
import json
import re
import subprocess
import sys
import tempfile
sys.dont_write_bytecode = True

import runtime_refresh_manual_patch as manual
import runtime_thermal_patch as thermal
from check_runtime_refresh_manual import check_source, Probe
from patch_runtime_jar import patch

def renumber(text):
    # Bijective local renumbering preserves the original executable layout.
    pieces = []
    for line in text.splitlines(True):
        if line.lstrip().startswith(('"', '#')):
            pieces.append(line)
        else:
            pieces.append(re.sub(r'\bv([0-8])\b', lambda m: 'v' + str(8-int(m[1])), line))
    return ''.join(pieces)

def mutate(source, variant):
    if variant == "metadata_labels":
        source = re.sub(r'(?m)^\s*\.line \d+\s*\n', '', source)
        source = re.sub(r':(cond|goto|try_start|try_end|catchall|catch)_(\w+)', r':moved_\1_\2', source)
        source = source.replace("const-string ", "const-string/jumbo ")
    elif variant == "locals_reordered":
        # Only the method with all nine locals can use the full permutation.
        body = manual.get_method(source, manual.METHODS[0])
        source = source.replace(body, renumber(body))
    elif variant == "extra_locals":
        try:
            body = manual.get_method(source, manual.METHODS[0])
            source = source.replace(body, body.replace(".locals 9", ".locals 14", 1))
        except ValueError:
            source = source.replace(".locals 5", ".locals 14")
    elif variant == "registers":
        for sig in manual.METHODS:
            try:
                body = manual.get_method(source, sig)
            except ValueError:
                continue
            params = 3 if sig == manual.METHODS[1] else 2 if sig in manual.METHODS[:3] else 1
            source = source.replace(body, re.sub(r'\.locals (\d+)', lambda m: '.registers '+str(int(m[1])+params), body, count=1))
    return source

def expect_fail(fn, label):
    try:
        fn()
    except (ValueError, RuntimeError, AssertionError, KeyError):
        return {"case": label, "result": "rejected"}
    raise AssertionError("Expected rejection: " + label)

class ThermalProbe(Probe):
    def __init__(self, source):
        self.source = source
        self.fields = {thermal.FIELD: False}
        self.calls = []
        self.logs = []

    def instance_of(self, obj, kind):
        return isinstance(obj, dict) and obj.get("class") == kind

    def static_field(self, field):
        assert field == "Landroid/system/OsConstants;->ENOENT:I"
        return 2

    def call(self, target, args):
        if target == "Ljava/lang/Throwable;->getCause()Ljava/lang/Throwable;":
            return args[0].get("cause")
        if target.startswith("Landroid/util/Slog;"):
            self.logs.append(("warn" if "->w(" in target else "error", args))
            return 0
        raise ValueError("Unexpected thermal call: " + target)

def thermal_checks(source):
    probe = ThermalProbe(source)
    errno = lambda number: {"class":"Landroid/system/ErrnoException;","errno":number}
    missing = {"class":"Ljava/io/FileNotFoundException;","cause":errno(2)}
    args = lambda error: [probe.fields, "ThermalResourceMonitor", "Error reading temperature", error]
    probe.run(thermal.LOG, arguments=args(missing))
    probe.run(thermal.LOG, arguments=args(missing))
    assert [x[0] for x in probe.logs] == ["warn"]
    for error in [
        {"class":"Ljava/io/IOException;"},
        {"class":"Ljava/lang/NumberFormatException;"},
        {"class":"Ljava/io/FileNotFoundException;"},
        {"class":"Ljava/io/FileNotFoundException;","cause":errno(13)},
    ]:
        probe.run(thermal.LOG, arguments=args(error))
    assert [x[0] for x in probe.logs] == ["warn"] + ["error"]*4
    probe.run(thermal.RESET, arguments=[probe.fields])
    assert probe.fields[thermal.FIELD] == 0
    probe.run(thermal.LOG, arguments=args(missing))
    assert [x[0] for x in probe.logs] == ["warn"] + ["error"]*4 + ["warn"]
    return 8

def guard_regressions():
    """Exercise production guard functions directly; no carrier build or ROM writes."""
    import ast
    import importlib.util
    import zipfile
    from runtime_repairs import Repairs
    port=Path(__file__).resolve().parents[3]
    results=[]
    def load(relative,name):
        path=port/relative
        spec=importlib.util.spec_from_file_location(name,path)
        value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
        return path,value
    def nested(path,value,name):
        node=next(n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n,ast.FunctionDef) and n.name==name)
        namespace=dict(value.__dict__)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),str(path),'exec'),namespace)
        return namespace[name]
    with tempfile.TemporaryDirectory(prefix='runtime-guard-') as tmp:
        tmp=Path(tmp);archive=tmp/'input.jar'
        with zipfile.ZipFile(archive,'w') as zipped:
            zipped.writestr('classes.dex',b'getOnePlus13ManualRefreshRate mOp13MissingTemperatureNodeLogged')
        instance=Repairs.__new__(Repairs);instance.record=tmp;instance.temp=tmp;instance.steps=[];instance.changed=[]
        instance.target=lambda rel:archive
        calls=[]
        def run(label,argv):
            calls.append(label);(tmp/'runtime-jar.json').write_text('{"changed_dex":[]}')
        instance.run=run
        instance.jar()
        assert calls==['runtime-jar'] and instance.changed==[]
        results.append({'case':'runtime_marker_still_runs_semantics_zero_build','result':'passed'})
    path,fod=load('features/oplus_fod_native/patch.py','audit_fod')
    lifecycle=nested(path,fod,'before_returns')
    body='.method public test()V\n    .locals 1\n    return-void\n.end method'
    good=lifecycle(body,'attach');assert lifecycle(good,'attach')==good
    results.append(expect_fail(lambda:lifecycle(good.replace('{p0 .. p0}','{v0 .. v0}'),'attach'),'fod_changed_lifecycle_argument'))
    results.append(expect_fail(lambda:lifecycle(good.replace('    return-void','    return-void\n    return-void'),'attach'),'fod_missing_second_return_hook'))
    path,notifications=load('features/notification_settings_native/patch.py','audit_notifications')
    good=notifications.at_last_return(body,'iconCount');assert notifications.at_last_return(good,'iconCount')==good
    results.append(expect_fail(lambda:notifications.at_last_return(good.replace('{p0 .. p0}','{v0 .. v0}'),'iconCount'),'notification_wrong_receiver'))
    visiblebody='.method public test(Ljava/lang/Object;Z)V\n    .locals 1\n    return-void\n.end method'
    good=notifications.visible(visiblebody);assert notifications.visible(good)==good
    results.append(expect_fail(lambda:notifications.visible(good.replace('move-result p2','move-result v0')),'notification_lost_visibility_result'))
    path,ifaa=load('features/oplus_ifaa_native/patch.py','audit_ifaa')
    attach=nested(path,ifaa,'attach');transact=nested(path,ifaa,'apply')
    good=attach(body);assert attach(good)==good
    results.append(expect_fail(lambda:attach(good.replace('{p0 .. p0}','{v0 .. v0}')),'ifaa_wrong_attach_receiver'))
    original='.method public onTransact(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z\n    .locals 1\n    # createByteArray()[B writeIntArray([I)V\n    const/4 v0, 0x0\n    return v0\n.end method'
    good=transact(original);assert transact(good)==good
    results.append(expect_fail(lambda:transact(good.replace('if-eqz v0','if-nez v0')),'ifaa_reversed_transact_gate'))
    path,charge=load('features/oplus_micharge_bridge/patch_framework.py','audit_charge')
    with tempfile.TemporaryDirectory(prefix='charge-partial-') as tmp:
        tmp=Path(tmp);path=tmp/'smali/com/android/server/MiuiBatteryServiceImpl$BatteryHandler.smali';path.parent.mkdir(parents=True)
        path.write_text('.class public Lcom/android/server/MiuiBatteryServiceImpl$BatteryHandler;\n.super Ljava/lang/Object;\n.method public oplusRequestChargeRefresh()V\n    .locals 0\n    return-void\n.end method')
        results.append(expect_fail(lambda:charge.patch(tmp),'charge_marker_missing_companions'))
    return results


def haptic_guard_regressions(current):
    """Validate source/owned haptic flows using actual previously decoded carriers."""
    import importlib.util
    port=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('haptic_audit',port/'features/oplus_mi_haptics/patch_runtime.py')
    h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
    current=Path(current);results=[]
    demo=h.class_file(current/'Settings/session/decoded','com/android/settings/haptic/HapticDemoVideoPreference.smali').read_text()
    accepted=h.one(h.methods(demo,'playExtPatternById(I)V'),'accepted demo').group()
    assert h.main_video(accepted)==accepted
    assert h.main_video(accepted.replace('.locals 2','.registers 4'))==accepted.replace('.locals 2','.registers 4')
    stock=h.STOCK_MAIN_VIDEO
    renamed=re.sub(r'\bv([0-4])\b',lambda m:'v'+str(4-int(m[1])),stock)
    aliases=stock.replace('p0','v5').replace('p1','v6')
    assert h.canonical_code(h.main_video(stock))==h.canonical_code(accepted)
    assert h.main_video(renamed)==h.main_video(stock)
    assert h.main_video(aliases)==h.main_video(stock)
    assert h.main_video(stock.replace('const-string ','const-string/jumbo '))==h.main_video(stock)
    results.append({'case':'haptic_demo_current_stock_register_alias_jumbo','result':'passed'})
    results.append(expect_fail(lambda:h.main_video(accepted.replace('{v0, p1, v1}','{v0, p1, v0}')),'haptic_demo_changed_arguments'))
    results.append(expect_fail(lambda:h.main_video(accepted.replace('const/4 v1, 0x1','const/4 v1, 0x0')),'haptic_demo_changed_strength'))
    results.append(expect_fail(lambda:h.main_video(accepted.splitlines()[0]+'\n    .locals 0\n    return-void\n.end method'),'haptic_demo_unknown_noop'))
    scale=h.class_file(current/'services/session/decoded','com/android/server/vibrator/VibrationSettings.smali').read_text()
    assert h.feedback_scale_method(scale)==scale
    method=h.one(h.methods(scale,'oplusFeedbackScale()F'),'scale').group()
    fresh=scale.replace(method,'');patched=h.feedback_scale_method(fresh)
    assert h.feedback_scale_method(patched)==patched
    results.append({'case':'haptic_scale_current_fresh_repeat','result':'passed'})
    results.append(expect_fail(lambda:h.feedback_scale_method(scale.replace('->mContext:Landroid/content/Context;\n\n    invoke-static {v0}, '+h.HELPER+'->feedbackScale','->mContext:Landroid/content/Context;\n\n    invoke-static {p0}, '+h.HELPER+'->feedbackScale')),'haptic_scale_changed_receiver'))
    results.append(expect_fail(lambda:h.feedback_scale_method(scale+'\n'+method),'haptic_scale_duplicate_method'))
    results.append(expect_fail(lambda:h.feedback_scale_method(fresh+'\n# oplusFeedbackScale'),'haptic_scale_marker_without_definition'))
    text=h.class_file(current/'miui-services/session/decoded','com/android/server/vibrator/VibratorManagerServiceImpl.smali').read_text()
    hal=h.one(h.methods(text,'getHal()Landroid/hardware/vibrator/IVibrator;'),'getHal').group()
    assert h.service_instance(hal)==hal
    legacy=hal.replace('"android.hardware.vibrator.IVibrator/default"','"android.hardware.vibrator.IVibrator/vibratorfeature"',1)
    assert h.service_instance(legacy)==hal
    renamed=re.sub(r'\bv([0-4])\b',lambda m:'v'+str(4-int(m[1])),legacy)
    assert h.service_instance(h.service_instance(renamed))==h.service_instance(renamed)
    results.append({'case':'haptic_hal_current_legacy_register_rename_repeat','result':'passed'})
    results.append(expect_fail(lambda:h.service_instance(hal.replace('invoke-static {v1}, Landroid/os/ServiceManager;','invoke-static {v2}, Landroid/os/ServiceManager;')),'haptic_hal_wrong_lookup_argument'))
    results.append(expect_fail(lambda:h.service_instance(hal.replace('->mVendorApiLevel:I','->changedApiLevel:I')),'haptic_hal_unknown_api_branch'))
    results.append(expect_fail(lambda:h.service_instance(hal.replace('    const/4 v2, 0x0','    const/4 v1, 0x0')),'haptic_hal_selected_name_overwritten'))
    with tempfile.TemporaryDirectory(prefix='haptic-plan-') as tmp:
        tmp=Path(tmp);decoded=tmp/'decoded'
        grid_source=h.class_file(current/'Settings/session/decoded','com/android/settings/haptic/widget/HapticGridView.smali')
        grid=decoded/'smali/com/android/settings/haptic/widget/HapticGridView.smali';grid.parent.mkdir(parents=True)
        grid.write_text(grid_source.read_text())
        demo_path=decoded/'smali/com/android/settings/haptic/HapticDemoVideoPreference.smali';demo_path.write_text(demo.replace(accepted,accepted.splitlines()[0]+'\n    .locals 0\n    return-void\n.end method'))
        before=grid.read_text()
        results.append(expect_fail(lambda:h.patch_settings(tmp,tmp/'payload',tmp/'report'),'haptic_settings_unknown_demo_before_write'))
        assert grid.read_text()==before
    return results


def main():
    official, accepted, output, port = map(Path, sys.argv[1:])
    output.mkdir(parents=True, exist_ok=True)
    fixtures, results = [], guard_regressions()
    sources = {}
    for module in [manual, thermal]:
        sources[module.CLASS] = next(official.glob("smali*/" + module.CLASS + ".smali")).read_text()
    for variant in ["current", "metadata_labels", "locals_reordered", "registers", "extra_locals"]:
        source = mutate(sources[manual.CLASS], variant)
        after, state = manual.transform(source)
        checks = check_source(after)
        assert manual.transform(after)[0] == after
        fixtures.append(("manual_" + variant, after))
        results.append({"case": "manual_" + variant, "branch_cases": len(checks["cases"]), "idempotent": True})
    for variant in ["current", "metadata_labels", "registers", "extra_locals"]:
        source = mutate(sources[thermal.CLASS], variant)
        if variant == "registers":
            source = source.replace(".locals 5", ".registers 6")
        after, state = thermal.transform(source)
        assert thermal.transform(after)[0] == after
        fixtures.append(("thermal_" + variant, after))
        results.append({"case": "thermal_" + variant, "idempotent": True, "log_branch_cases": thermal_checks(after)})
    for module in [manual, thermal]:
        source = next(accepted.glob("smali*/" + module.CLASS + ".smali")).read_text()
        after, state = module.transform(source)
        assert after == source and state["state"] == "legacy_verified"
        if module is manual:
            check_source(after)
        results.append({"case": "accepted_legacy_" + module.CLASS.split("/")[-1], "state": state["state"]})
    results.append(expect_fail(lambda: manual.transform(sources[manual.CLASS].replace("isForceSkip90hzScenario()Z","changedSkipScenario()Z")), "missing_conversion_anchor"))
    results.append(expect_fail(lambda: manual.transform(sources[manual.CLASS] + "\n.method private " + manual.HELPER_NAME + "\n.locals 0\nreturn p0\n.end method\n"), "partial_manual_marker"))
    results.append(expect_fail(lambda: thermal.transform(sources[thermal.CLASS].replace("Ljava/lang/Integer;->parseInt","Ljava/lang/Long;->parseLong")), "missing_sample_parser"))
    with tempfile.TemporaryDirectory(prefix="runtime-layout-") as tmp:
        tmp = Path(tmp)
        for dex, module in [("smali_classes7", manual), ("smali_classes3", thermal)]:
            p = tmp / "decoded" / dex / (module.CLASS + ".smali")
            p.parent.mkdir(parents=True, exist_ok=True);p.write_text(sources[module.CLASS])
        data = patch(tmp, tmp / "report")
        assert data["changed_dex"] == ["classes3.dex", "classes7.dex"]
        assert patch(tmp, tmp / "report")["changed_dex"] == []
        results.append({"case":"dynamic_dex_owners_and_repeat", "owners":["classes3.dex","classes7.dex"]})
    with tempfile.TemporaryDirectory(prefix="runtime-atomic-") as tmp:
        tmp = Path(tmp)
        for module in [manual, thermal]:
            p = tmp / "decoded/smali" / (module.CLASS + ".smali")
            p.parent.mkdir(parents=True, exist_ok=True);p.write_text(sources[module.CLASS])
        t = tmp / "decoded/smali" / (thermal.CLASS + ".smali")
        t.write_text(t.read_text().replace("readTemperature()I", "changedTemperature()I"))
        m = tmp / "decoded/smali" / (manual.CLASS + ".smali")
        before = m.read_text()
        results.append(expect_fail(lambda: patch(tmp, tmp / "report"), "plan_both_before_write"))
        assert m.read_text() == before

    # Use the repository Apktool's own SmaliBuilder to assemble each transformed
    # class, including register/label mutations. No project APK/JAR is installed.
    java = output / "RuntimeSmaliCompile.java"
    java.write_text("""
import java.io.File;
import brut.androlib.smali.SmaliBuilder;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.writer.builder.DexBuilder;
import com.android.tools.smali.dexlib2.writer.io.FileDataStore;
public final class RuntimeSmaliCompile {
 public static void main(String[] args) throws Exception {
  DexBuilder dex = new DexBuilder(new Opcodes(29));
  if (!new SmaliBuilder(37).buildFile(new File(args[0]), dex)) throw new Exception("Smali assembly failed");
  dex.writeTo(new FileDataStore(new File(args[1])));
 }
}
""")
    jar = port / "host_tools/apktool_3.0.3.jar"
    commands = [["javac", "-cp", str(jar), "-d", str(output), str(java)]]
    with (output / "assembler.log").open("w") as log:
        subprocess.run(commands[0],check=True,stdout=log,stderr=subprocess.STDOUT)
        for label, source in fixtures:
            path = output / (label + ".smali")
            path.write_text(source)
            cmd = ["java","-cp",str(jar)+":"+str(output),"RuntimeSmaliCompile",str(path),str(output/(label+".dex"))]
            commands.append(cmd)
            subprocess.run(cmd,check=True,stdout=log,stderr=subprocess.STDOUT)
    data = {"status":"passed","cases":results,"assembled_classes":len(fixtures),"commands":commands,
            "scope":"offline actual-smali branch probes and repository assembler; no phone or ROM writes"}
    (output/"semantic-runtime-tests.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({"tests":len(results),"assembled":len(fixtures),"status":"passed"}))

if __name__ == "__main__":
    if sys.argv[1:2]==['--haptics-only']:
        print(json.dumps({'status':'passed','cases':haptic_guard_regressions(sys.argv[2])},indent=2))
    elif sys.argv[1:]==['--guards-only']:
        print(json.dumps({'status':'passed','cases':guard_regressions()},indent=2))
    else:
        main()
