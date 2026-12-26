#!/usr/bin/env python3
"""Compile the native ROM policy using explicitly supplied target hardware."""
from pathlib import Path
import argparse
import json
import re
import sys
HERE=Path(__file__).resolve().parent
PORT=HERE.parents[2]
sys.path.insert(0,str(PORT/"tools"))
from native_smali import build_helpers
def load_hardware(config):
    config=Path(config)
    values=json.loads(config.read_text())
    required={"PANEL","FOD_INPUT","FOD_SCAN","TOUCH_INPUT","TOUCH_SCAN","SLIDER_INPUT","SLIDER_SCAN","SLIDER_PATH","ENABLE_NODE","MASK_NODE","COORD_NODE","DOUBLE_GESTURE","SINGLE_GESTURE","DOUBLE_ENABLE","SINGLE_ENABLE","DOUBLE_MASK","SINGLE_MASK","PICKUP_TYPE","MOVEMENT_TYPE"}
    if set(values)!=required:raise RuntimeError("Hardware parameter keys differ: "+str(set(values)^required))
    integers={"PANEL","TOUCH_SCAN","SLIDER_SCAN","FOD_SCAN","ENABLE_NODE","MASK_NODE","COORD_NODE","DOUBLE_GESTURE","SINGLE_GESTURE","PICKUP_TYPE","MOVEMENT_TYPE"}
    for key in integers:
        if type(values[key]) is not int or not 0<=values[key]<=2147483647:
            raise RuntimeError("Invalid integer hardware parameter: "+key)
    for key in required-integers:
        if not isinstance(values[key],str) or not values[key]:
            raise RuntimeError("Invalid string hardware parameter: "+key)
    for key in ("TOUCH_INPUT","SLIDER_INPUT","FOD_INPUT"):
        if not re.fullmatch(r"[A-Za-z0-9_-]+",values[key]):
            raise RuntimeError("Input name cannot be used as a keylayout name: "+key)
    for key in ("TOUCH_SCAN","SLIDER_SCAN","FOD_SCAN"):
        if not 1<=values[key]<=767:raise RuntimeError("Invalid Linux scan code: "+key)
    if len({values[k] for k in ("TOUCH_INPUT","SLIDER_INPUT","FOD_INPUT")})!=3:
        raise RuntimeError("Input device names must be distinct")
    if len({values[k] for k in ("ENABLE_NODE","MASK_NODE","COORD_NODE")})!=3:
        raise RuntimeError("Touch node identifiers must be distinct")
    if values["PANEL"]>31:raise RuntimeError("Invalid panel identifier")
    if not re.fullmatch(r"/proc/[A-Za-z0-9_/-]+",values["SLIDER_PATH"]):
        raise RuntimeError("Invalid slider proc path")
    for key in ("DOUBLE_ENABLE","SINGLE_ENABLE","DOUBLE_MASK","SINGLE_MASK"):
        if not values[key].isdigit() or int(values[key])>2147483647:
            raise RuntimeError("Invalid touch node value: "+key)
    return values

def build(config, output):
    values=load_hardware(config);output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    lines=["package com.android.internal.oplus;","public final class OplusWakeHardware {"," private OplusWakeHardware(){}"]
    for key,value in sorted(values.items()):
        if not re.fullmatch("[A-Z_]+",key):raise RuntimeError("Invalid key")
        if type(value) is int and 0<=value<=2147483647:lines.append(" public static final int "+key+"="+str(value)+";")
        elif isinstance(value,str):lines.append(" public static final String "+key+"="+json.dumps(value)+";")
        else:raise RuntimeError("Invalid value: "+key)
    lines.append("}")
    generated=output/"OplusWakeHardware.java";generated.write_text("\n".join(lines)+"\n")
    payload=build_helpers(PORT,sorted((HERE/"java").glob("*.java"))+[generated],output)
    (output/"hardware.json").write_text(json.dumps(values,indent=2)+"\n")
    build_assets(config,output)
    return payload

def build_assets(config, output):
    """Refresh current keylayouts/metadata without rebuilding Java or reusing stale assets."""
    values=load_hardware(config);output=Path(output)
    keylayouts=output/"assets/odm/usr/keylayout";keylayouts.mkdir(parents=True,exist_ok=True)
    metadata=output/"metadata";metadata.mkdir(parents=True,exist_ok=True)
    contexts=["/odm/usr u:object_r:vendor_file:s0","/odm/usr/keylayout u:object_r:vendor_keylayout_file:s0"]
    fsconfig=["odm/usr 0 0 0755","odm/usr/keylayout 0 0 0755"]
    names=[]
    for device,scan,key in (("TOUCH_INPUT","TOUCH_SCAN","F4"),("SLIDER_INPUT","SLIDER_SCAN","F3")):
        input_names=[values[device]]
        if device=="SLIDER_INPUT":input_names.append("oplus,"+values[device])
        for input_name in input_names:
            name=re.sub(r"[^A-Za-z0-9_-]","_",input_name)+".kl";path="odm/usr/keylayout/"+name
            (keylayouts/name).write_text("# Delivered to the ROM input policy before any screen wake.\nkey "+str(values[scan])+" "+key+" WAKE\n")
            contexts.append("/odm/usr/keylayout/"+re.escape(name)+" u:object_r:vendor_keylayout_file:s0")
            fsconfig.append(path+" 0 0 0644")
            names.append(name)
    (metadata/"odm.contexts.patch").write_text("\n".join(contexts)+"\n")
    (metadata/"odm.fsconfig.patch").write_text("\n".join(fsconfig)+"\n")
    (metadata/"keylayout-files.txt").write_text("\n".join(names)+"\n")
    return names
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--config",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();print(build(a.config,a.out))
