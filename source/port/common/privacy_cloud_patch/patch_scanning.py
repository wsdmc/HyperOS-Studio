"""Guard scan and antivirus database shutdown, with explicit failure completion.

Semantic locators reject missing/ambiguous evidence before mutation. Original ROM,
APK signing materials and existing databases are never modified by this module.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import (Tree, Plan, PatchError, annotations, require,
                            _manifest_package, _result)

VERSION = 1
PROFILE = "guard-scanning"
PACKAGE = "com.miui.guardprovider"
POLICY = "Scanning and antivirus updates disabled by local privacy policy"
CTX = "Landroid/content/Context;"
STR = "Ljava/lang/String;"
OBJ = "Ljava/lang/Object;"
ICS = "Landroid/os/ICancellationSignal;"


def unique(values, rule):
    values = list(values)
    require(len(values) == 1, f"{rule}: expected exactly 1, found {len(values)}")
    return values[0]


def replace(plan, rule, method, code, registers=2, action="fail-unavailable"):
    require(method.name not in ("<init>", "<clinit>"), f"{rule}: lifecycle replacement forbidden")
    text = (f".method {method.head}\n    .locals {registers}\n\n"
            + annotations(method.body) + code.strip("\n") + "\n.end method")
    plan.add(rule, method, text, action)


def unavailable(plan, rule, method):
    replace(plan, rule, method, f'''    new-instance v0, Ljava/lang/UnsupportedOperationException;
    const-string v1, "{POLICY}"
    invoke-direct {{v0, v1}}, Ljava/lang/UnsupportedOperationException;-><init>(Ljava/lang/String;)V
    throw v0''')


def scan_failure(plan, rule, method, callback, callback_reg):
    require(method.ret in ("I", "V"), f"{rule}: invalid return")
    ending = "return v0" if method.ret == "I" else "return-void"
    replace(plan, rule, method, f'''    const/4 v0, -0x1
    const/4 v1, 0x0
    if-eqz {callback_reg}, :privacy_scan_done
    :privacy_scan_try
    invoke-interface {{{callback_reg}, v0, v1}}, {callback.identity}
    :privacy_scan_end
    .catch Landroid/os/RemoteException; {{:privacy_scan_try .. :privacy_scan_end}} :privacy_scan_catch
    goto :privacy_scan_done
    :privacy_scan_catch
    move-exception v1
    :privacy_scan_done
    {ending}''')


def build(tree):
    p = Plan(tree)
    witnesses = {}

    def witness(m):
        witnesses[m.identity] = {"class": m.owner, "signature": m.signature,
                                 "exact": m.text, "strings": [], "calls": []}
        return m

    # Derive the obfuscated observer interfaces from documented completion wrappers.
    scan_wrapper = witness(tree.one("ng_scan_completion", strings=("onScanCompleted already called, ignoring: code=",), params="I"+STR, ret="V"))
    scan_callback = witness(tree.by_id[unique((c for c in scan_wrapper.calls
        if c.endswith("(I"+STR+")V") and c.split("->")[0] != scan_wrapper.owner), "scan callback")])
    update_wrapper = witness(tree.one("ng_update_completion", strings=("onUpdateFinished already called, ignoring: result=",), params="I", ret="V"))
    update_callback = witness(tree.by_id[unique((c for c in update_wrapper.calls
        if c.endswith("(I)V") and not c.startswith("Ljava/")), "update callback")])

    path_scan = tree.one("ng_paths", strings=("Path traversal is not allowed: ", "use_cloud_scan"),
                         params="Ljava/util/ArrayList;"+scan_callback.owner+"Landroid/os/Bundle;", ret=ICS)
    package_scan = tree.one("ng_packages", strings=("Package not found: ", "packageNames is empty."),
                            calls=(path_scan.identity,), owner=path_scan.owner, ret=ICS)
    update = tree.one("ng_update", owner=path_scan.owner, strings=("Submit: ", "VirusScanManagerService"),
                      params=update_callback.owner, ret=ICS)
    permission = witness(tree.one("scan_permission", strings=("com.miui.guardprovider.permission.VirusScanNG", "Permission denied."), name="run", params="", ret="V"))
    field = unique(re.findall(r"iget-object [vp]\d+, [vp]\d+, ("+re.escape(path_scan.owner)+r"->[^:\s]+:"+re.escape(permission.owner)+r")", path_scan.body), "permission field")
    for m in (path_scan, package_scan, update):
        require(permission.identity in m.calls and field in m.body, "NG permission call missing")
        executable = [s.strip() for s in m.body.splitlines() if s.strip() and not s.strip().startswith((".", "#", ":"))]
        at = next(i for i,s in enumerate(executable) if permission.identity in s)
        require(at <= 3 and all(s.startswith(("move-object", "iget-object", "invoke-virtual")) for s in executable[:at+1]), "permission must precede effects")
    transport_seed = witness(tree.one("cancellation_helpers", name="<clinit>", strings=("createTransport", "fromTransport", "setRemote")))
    transport = witness(tree.one("cancellation_create", owner=transport_seed.owner, static=True, params="", ret=ICS))
    from_transport = witness(tree.one("cancellation_local", owner=transport_seed.owner, static=True, params=ICS, ret="Landroid/os/CancellationSignal;"))
    require(transport.identity in path_scan.calls and from_transport.identity in path_scan.calls, "unproven cancellation helper")
    for rule,m,callback,reg in (("ng_path_scan", path_scan, scan_callback, "p2"),
                                 ("ng_package_scan", package_scan, scan_callback, "p2"),
                                 ("ng_database_update", update, update_callback, "p1")):
        is_scan = callback == scan_callback
        args = f"{reg}, v0, v1" if is_scan else f"{reg}, v0"
        code = f'''    iget-object v0, p0, {field}
    invoke-virtual {{v0}}, {permission.identity}
    invoke-static {{{reg}}}, Ljava/util/Objects;->requireNonNull(Ljava/lang/Object;)Ljava/lang/Object;
    const/4 v0, {'-0x2' if is_scan else '-0x1'}
    const-string v1, "{POLICY}"
    :privacy_completion_try
    invoke-interface {{{args}}}, {callback.identity}
    :privacy_completion_end
    .catch Landroid/os/RemoteException; {{:privacy_completion_try .. :privacy_completion_end}} :privacy_completion_catch
    goto :privacy_transport
    :privacy_completion_catch
    move-exception v1
    :privacy_transport
    invoke-static {{}}, {transport.identity}
    move-result-object v0
    if-eqz v0, :privacy_transport_done
    invoke-static {{v0}}, {from_transport.identity}
    move-result-object v1
    if-eqz v1, :privacy_transport_done
    invoke-virtual {{v1}}, Landroid/os/CancellationSignal;->cancel()V
    :privacy_transport_done
    return-object v0'''
        replace(p,rule,m,code)

    legacy = tree.one("legacy_scan", strings=("scan path is empty or task number overflows ! ", "AntivirusManager"), ret="I")
    cb_id = unique((c for c in legacy.calls if re.search(r"\(I\[L[^;]+;\)V$",c)), "legacy scan callback")
    legacy_cb = witness(tree.by_id[cb_id])
    require(legacy.params == "["+STR+legacy_cb.owner+"ZI"+STR, "legacy scan prototype changed")
    legacy_scene = tree.one("legacy_scene", owner=legacy.owner, strings=("startScanAsScene ",), calls=(legacy.identity,), ret="I")
    full_scan = tree.one("legacy_full", owner=legacy.owner, params=legacy_cb.owner+"Z", ret="V", static=False)
    require(full_scan.identity in legacy_scene.calls, "legacy full scan link missing")
    for rule,m,reg in (("legacy_paths",legacy,"p2"),("legacy_scene",legacy_scene,"p2"),("legacy_full",full_scan,"p1")):
        scan_failure(p,rule,m,legacy_cb,reg)

    # Replace exactly the legacy update transaction, retaining every other Binder
    # transaction and the original common interface/permission checks.
    binder = tree.one("legacy_update_binder", name="onTransact", params="ILandroid/os/Parcel;Landroid/os/Parcel;I", ret="Z",
                      strings=("updateScan on Server, but user is locked, skip.",))
    marker = binder.text.index('"updateScan on Server, but user is locked, skip."')
    starts = list(re.finditer(r"^    :pswitch_[^\n]+$",binder.text[:marker],re.M))
    require(starts, "legacy update case start missing")
    start = starts[-1].start()
    next_case = re.search(r"^    :pswitch_[^\n]+$",binder.text[marker:],re.M)
    require(next_case is not None, "legacy update case end missing")
    end = marker+next_case.start()
    block = binder.text[start:end]
    prefix = re.match(r"(    :pswitch_[^\n]+\n\s*invoke-virtual \{([vp]\d+)\}, Landroid/os/Parcel;->readStrongBinder\(\)Landroid/os/IBinder;\s*move-result-object ([vp]\d+)\s*invoke-static \{\3\}, (L[^\n]+->[^\n]+\(Landroid/os/IBinder;\)"+re.escape(legacy_cb.owner)+r")\s*move-result-object \3\n)",block)
    require(prefix is not None, "legacy update observer conversion changed")
    observer = prefix[3]
    result_type = unique(re.findall(r"new-instance ([vp]\d+), (L[^;]+;)",block[:block.index("if-eqz")]), "legacy update result")
    item_reg, item_type = result_type
    name_field = unique(re.findall(r"iput-object [vp]\d+, "+item_reg+r", ("+re.escape(item_type)+r"->[^:]+:Ljava/lang/String;)",block), "legacy update engine field")
    result_field = unique(re.findall(r"iput [vp]\d+, "+item_reg+r", ("+re.escape(item_type)+r"->[^:]+:I)",block), "legacy update status field")
    update_item = witness(tree.by_id[unique((c for c in binder.calls if c.startswith(legacy_cb.owner+"->") and c.endswith("("+item_type+")V")), "legacy update item callback")])
    finish_ids = set(c for c in re.findall(r"invoke-interface[^\n]+, (L[^\n]+)",block) if c.startswith(legacy_cb.owner+"->") and c.endswith("(I)V"))
    update_finish = witness(tree.by_id[unique(finish_ids, "legacy update finish callback")])
    ending = re.search(r"invoke-virtual \{([vp]\d+)\}, Landroid/os/Parcel;->writeNoException\(\)V\s*invoke-virtual \{\1, ([vp]\d+)\}, Landroid/os/Parcel;->writeInt\(I\)V\s*goto/16 (:[^\s]+)\s*$",block)
    require(ending is not None, "legacy update return shape changed")
    require(observer == "v0" and item_reg == "v1", "unsupported legacy case register layout")
    require("Ljava/util/concurrent/Executor;->execute(Ljava/lang/Runnable;)V" in block, "legacy task submit missing")
    virus_worker = witness(tree.one("legacy_virus_download_worker", name="run", params="", ret="V",
                                    strings=("https://api.sec.miui.com/antivirus/viruses", "antivirus_db_version")))
    require(virus_worker.owner+"-><init>(I)V" in block,
            "legacy virus worker is no longer scheduled by reviewed transaction")
    new = prefix[1] + f'''
    if-eqz v0, :privacy_update_done
    new-instance v1, {item_type}
    invoke-direct {{v1}}, Ljava/lang/Object;-><init>()V
    const-string v2, ""
    iput-object v2, v1, {name_field}
    const/4 v2, 0x2
    iput v2, v1, {result_field}
    :privacy_update_item_try
    invoke-interface {{v0, v1}}, {update_item.identity}
    :privacy_update_item_end
    .catch Landroid/os/RemoteException; {{:privacy_update_item_try .. :privacy_update_item_end}} :privacy_update_item_catch
    goto :privacy_update_finish
    :privacy_update_item_catch
    move-exception v1
    :privacy_update_finish
    const/4 v1, -0x1
    :privacy_update_finish_try
    invoke-interface {{v0, v1}}, {update_finish.identity}
    :privacy_update_finish_end
    .catch Landroid/os/RemoteException; {{:privacy_update_finish_try .. :privacy_update_finish_end}} :privacy_update_finish_catch
    goto :privacy_update_done
    :privacy_update_finish_catch
    move-exception v1
    :privacy_update_done
    const/4 {ending[2]}, -0x1
    invoke-virtual {{{ending[1]}}}, Landroid/os/Parcel;->writeNoException()V
    invoke-virtual {{{ending[1]}, {ending[2]}}}, Landroid/os/Parcel;->writeInt(I)V
    goto/16 {ending[3]}

'''
    # Apart from the switch entry no outside branch may enter the removed case.
    inside_labels = set(re.findall(r"^\s*(:[\w]+)\s*$",block,re.M)) - {starts[-1][0].strip()}
    outside = binder.text[:start]+binder.text[end:]
    require(not any(re.search(re.escape(label)+r"(?![\w])",outside) for label in inside_labels), "external branch into update case")
    patched_binder = binder.text[:start]+new+binder.text[end:]
    event_marker = patched_binder.index('"exception happens when findInBWList:"')
    event_starts = list(re.finditer(r"^    :pswitch_[^\n]+$",patched_binder[:event_marker],re.M))
    require(event_starts, "local database scan case missing")
    event_start = event_starts[-1].start()
    event_next = re.search(r"^    :pswitch_[^\n]+$",patched_binder[event_marker:],re.M)
    require(event_next is not None, "local database scan case end missing")
    event_end = event_marker+event_next.start()
    event_block = patched_binder[event_start:event_end]
    event_prefix = re.match(r"(    :pswitch_[^\n]+\n\s*invoke-virtual \{([vp]\d+)\}, Landroid/os/Parcel;->readString\(\)Ljava/lang/String;\s*move-result-object [vp]\d+\s*invoke-virtual \{\2\}, Landroid/os/Parcel;->readInt\(\)I\s*move-result [vp]\d+\n)",event_block)
    require(event_prefix is not None, "local database scan parcel contract changed")
    require(all(s in event_block for s in ('"antivirus_db"','"update riskgraydb"','"file md5 = "')), "local database scan evidence missing")
    require("->writeInt(I)V" not in event_block and "->writeString(Ljava/lang/String;)V" not in event_block, "local database event gained a result")
    event_ending = re.search(r"(    invoke-virtual \{[vp]\d+\}, Landroid/os/Parcel;->writeNoException\(\)V\s*goto/16 :[^\s]+)\s*$",event_block)
    require(event_ending is not None, "local database event completion changed")
    event_labels = set(re.findall(r"^\s*(:[\w]+)\s*$",event_block,re.M)) - {event_starts[-1][0].strip()}
    event_outside = patched_binder[:event_start]+patched_binder[event_end:]
    require(not any(re.search(re.escape(label)+r"(?![\w])",event_outside) for label in event_labels), "external branch into local database event")
    event_new = event_prefix[1]+"\n"+event_ending[1]+"\n\n"
    patched_binder = patched_binder[:event_start]+event_new+patched_binder[event_end:]
    p.add("legacy_database_update",binder,patched_binder,"update-failure-and-stop-local-database-event")

    sync = tree.one("provider_sync_scan", owner="Lcom/miui/guardprovider/GuardProvider;", strings=("syncScan: ", "copy.apk"), params=STR+STR+"Z", ret="Landroid/database/MatrixCursor;")
    require(legacy.identity in sync.calls, "provider legacy scan link missing")
    p.stub("provider_sync_unavailable",sync,"null")

    sdk_scan = tree.one("sdk_scan_pipeline", strings=("scan_params", "virus_scanning", "black_gray_scanning", "flamingo_dispatcher"), static=True, ret=OBJ)
    scan_launches = tree.find(owner=sdk_scan.owner, strings=("Cancel the previous.",), ret="V", static=True, contains=("Ljava/util/function/Consumer;", "Ljava/util/ArrayList;"))
    require(len(scan_launches) in (0, 1), f"sdk_scan_launch: expected 0 or 1, found {len(scan_launches)}")
    inlined_mi_cancel = ()
    if scan_launches:
        scan_launch = scan_launches[0]
        update_launch = unique((m for m in tree.find(owner=sdk_scan.owner, strings=("Cancel the previous.",), ret="V", static=True)
                                if m.params.startswith(sdk_scan.owner+"Ljava/util/function/IntConsumer;")), "sdk_update_launch")
        require(scan_launch.params.startswith(sdk_scan.owner+"Ljava/util/ArrayList;") and scan_launch.params.endswith("Ljava/util/function/ObjIntConsumer;Ljava/util/function/Consumer;II"), "SDK scan completion location changed")
        require(len(re.findall(r"L[^;]+;|\[[A-Z]|[IZ]",scan_launch.params)) == 9, "SDK scan argument count changed")
        require(re.fullmatch(re.escape(sdk_scan.owner)+r"Ljava/util/function/IntConsumer;L[^;]+;I",update_launch.params), "SDK update completion location changed")
        replace(p,"sdk_scan_fail_completion",scan_launch,f'''    if-eqz p6, :privacy_sdk_scan_done
    new-instance v0, Ljava/util/concurrent/CancellationException;
    const-string v1, "{POLICY}"
    invoke-direct {{v0, v1}}, Ljava/util/concurrent/CancellationException;-><init>(Ljava/lang/String;)V
    invoke-interface {{p6, v0}}, Ljava/util/function/Consumer;->accept(Ljava/lang/Object;)V
    :privacy_sdk_scan_done
    return-void''')
        replace(p,"sdk_update_fail_completion",update_launch,'''    if-eqz p1, :privacy_sdk_update_done
    const/4 v0, -0x1
    invoke-interface {p1, v0}, Ljava/util/function/IntConsumer;->accept(I)V
    :privacy_sdk_update_done
    return-void''',1)
    else:
        require(not tree.find(owner=sdk_scan.owner, strings=("Cancel the previous.",)), "SDK launcher moved unexpectedly")
        mi_owner = "Lcom/miui/guardprovider/engine/mi/MiEngineNG;"
        mi_scan = tree.one("sdk_scan_inlined_launch", owner=mi_owner, strings=("Cancel the previous.", "scan: count "), ret="V", static=False)
        require(re.fullmatch(r"Ljava/util/ArrayList;L[^;]+;Z", mi_scan.params) is not None, "Inlined SDK scan prototype changed")
        constructed = {c.split("->", 1)[0] for c in mi_scan.calls if "->" in c and c.split("->", 1)[1].startswith("<init>(")}
        require(any(sdk_scan.identity in cm.calls for owner in constructed for cm in tree.by_owner.get(owner, ())),
                "Inlined SDK scan does not invoke SDK scan pipeline")
        inlined_mi_cancel = tuple(tree.find(owner=mi_owner, strings=("Cancel the previous.",)))
        require(len(inlined_mi_cancel) == 2, "Unexpected inlined MiEngineNG launcher count")
        unavailable(p,"sdk_scan_inlined_launch_unavailable",mi_scan)
    unavailable(p,"sdk_scan_pipeline_unavailable",sdk_scan)

    # Dedicated FlamingoNG engine (when split from legacy MiEngineNG SDK): fail both
    # scan and database update launchers/pipelines without cloud/SDK execution or hangs.
    flamingo_pipes = tree.find(strings=("scan_params", "virus_scanning", "black_gray_scanning", "flamingo_dispatcher"),
                               static=False, ret=OBJ)
    flamingo_closes = tree.find(name="close", params="", ret="V", strings=("FlamingoNG closed",), static=False)
    require(len(flamingo_pipes) == len(flamingo_closes) and len(flamingo_pipes) in (0, 1),
            "FlamingoNG session/pipeline shape changed")
    if flamingo_pipes:
        flamingo_scan_pipe = flamingo_pipes[0]
        witness(flamingo_closes[0])
        flamingo_scan_launch = tree.one(
            "flamingo_ng_scan_launch",
            strings=("Flamingo scan failed.", "The previous scan session has not finished yet.", "FlamingoNG is closed."),
            ret="V", static=False,
        )
        require('name = "Flamingo"' in tree.files[tree.classes[flamingo_scan_launch.owner][0]],
                "FlamingoNG engine annotation missing")
        require(re.fullmatch(r"Ljava/util/List;L[^;]+;", flamingo_scan_launch.params) is not None,
                "FlamingoNG scan launch prototype changed")
        require(any(c.startswith(flamingo_scan_pipe.owner + "-><init>(") for c in flamingo_scan_launch.calls),
                "FlamingoNG scan launch does not construct scan task")
        flamingo_update_launch = tree.one(
            "flamingo_ng_update_launch",
            owner=flamingo_scan_launch.owner,
            strings=("The previous update session has not finished yet.", "FlamingoNG is closed."),
            ret="V", static=False,
        )
        require(re.fullmatch(r"L[^;]+;", flamingo_update_launch.params) is not None,
                "FlamingoNG update launch prototype changed")
        task_base = flamingo_scan_pipe.super
        require(task_base != OBJ, "FlamingoNG task base class missing")
        flamingo_update_pipe = unique(
            [m for m in tree.find(superclass=task_base, name=flamingo_scan_pipe.name,
                                  params=flamingo_scan_pipe.params, ret=OBJ, static=False)
             if m.owner != flamingo_scan_pipe.owner
             and any(c.startswith(m.owner + "-><init>(") for c in flamingo_update_launch.calls)],
            "flamingo_ng_update_pipeline",
        )
        collector_cls = flamingo_update_launch.params
        collector_fail = witness(tree.by_id[unique(
            {c for m in tree.by_owner.get(flamingo_update_pipe.owner, ())
             for c in m.calls if c.startswith(collector_cls + "->") and c.endswith("(I)V")},
            "flamingo_ng_update_collector",
        )])
        unavailable(p, "flamingo_ng_scan_launch_unavailable", flamingo_scan_launch)
        unavailable(p, "flamingo_ng_scan_pipeline_unavailable", flamingo_scan_pipe)
        replace(p, "flamingo_ng_update_fail_completion", flamingo_update_launch, f'''    if-eqz p1, :privacy_flamingo_update_done
    const/4 v0, -0x1
    invoke-virtual {{p1, v0}}, {collector_fail.identity}
    :privacy_flamingo_update_done
    return-void''', 1)
        unavailable(p, "flamingo_ng_update_pipeline_unavailable", flamingo_update_pipe)

    # Endpoint annotations are evidence only; never turn abstract Retrofit APIs
    # into fake successful implementations. Close all reviewed direct callers.
    has_safetynet = bool(tree.find(strings=("SafetyNet",)))
    endpoint_specs = {
        "/risk/scan": [("CloudScanner", "Scanning...")],
        "/virus/v2/feature/codeList": [("chs ", "black grays chs ")],
        "/virus/blocklist": [("blacklist ", "Check failed.")],
        "/virus/allowlist": ([("SafetyNet", "allowlistVersion")] if has_safetynet else []) + [("whitelist(", "No update.")],
        "/blackGrays/feature/codeList": [("chs ", "black grays chs ")],
        "/blackGrays/blocklist": [("chs ", "black grays chs ")],
        "/risk/text": [("texts ", "update text successfully:")],
        "/antivirus/whitelist": [("WhitelistRepository", "refreshFromNetwork: saved ")],
    }
    if tree.find(contains=('value = "/collectRule/ruleList"',)):
        endpoint_specs["/collectRule/ruleList"] = [("hunting rules ", "Check failed.")]
    blocked = set()
    for endpoint,specs in endpoint_specs.items():
        api = witness(tree.one("endpoint_"+endpoint, contains=('value = "'+endpoint+'"',)))
        require("abstract" in api.head.split(), f"{endpoint}: expected abstract network API")
        callers = tree.find(calls=(api.identity,))
        require(len(callers) == len(specs), f"{endpoint}: direct caller count changed")
        for anchors in specs:
            m = tree.one("caller_"+endpoint, calls=(api.identity,), strings=anchors)
            if m.identity not in blocked:
                if endpoint == "/antivirus/whitelist":
                    p.stub("legacy_whitelist_repository",m)
                else:
                    unavailable(p,"stop_"+endpoint.strip("/").replace("/","_")+"_"+str(len(blocked)),m)
                blocked.add(m.identity)
    legacy_white = tree.one("legacy_whitelist_download", strings=("https://api.sec.miui.com/antivirus/whitelist", "mi_virus_white_db"), params=CTX, ret="V", static=True)
    p.stub("legacy_whitelist_download",legacy_white)

    # Each legacy database engine completion must decrement its existing task
    # counter and report item failure; q63's normal cleanup remains authoritative.
    engine = "Lcom/miui/guardprovider/engine/mi/MiEngineNG;"
    require(engine in tree.classes, "MiEngineNG missing")
    base = tree.classes[engine][1]
    engine_done = witness(tree.one("engine_update_completion", strings=("onUpdateItemFinished", "onUpdateFinished"), params="I", ret="V"))
    engine_updates = tree.find(superclass=base, params=engine_done.owner, ret="V", static=False)
    require(len(engine_updates) == 4, "legacy engine update count changed")
    require({m.owner.rsplit("/",1)[-1] for m in engine_updates} == {"AvlEngine;","MiEngine;","MiEngineNG;","TencentEngine;"}, "legacy engine set changed")
    for m in engine_updates:
        replace(p,"engine_update_"+m.owner.rsplit("/",1)[-1][:-1],m,f'''    if-eqz p1, :privacy_engine_update_done
    const/4 v0, 0x2
    invoke-virtual {{p1, v0}}, {engine_done.identity}
    :privacy_engine_update_done
    return-void''',1)
    require({m.identity for m in inlined_mi_cancel} <= p.targets, "Unpatched inlined MiEngineNG launcher")

    # Remote action results use their original -3 failure representation, without
    # binding services, enumerating packages, waiting, or writing a clean result.
    remote_update = tree.one("remote_update", owner="Lcom/miui/guardprovider/action/impl/UpdateVirusDatabaseAction;", strings=("update failed: result=", "database updated"), params=CTX+OBJ)
    remote_scan = tree.one("remote_scan", owner="Lcom/miui/guardprovider/action/impl/ScanAction;", strings=("scan_and_process", "scanned="), params=CTX+OBJ, ret=remote_update.ret)
    status = unique(set(re.findall(r"iput [vp]\d+, [vp]\d+, ("+re.escape(remote_update.ret)+r"->[^:]+:I)",remote_update.body)), "action result status")
    message = unique(set(re.findall(r"iput-object [vp]\d+, [vp]\d+, ("+re.escape(remote_update.ret)+r"->[^:]+:Ljava/lang/String;)",remote_update.body)), "action result message")
    for rule,m in (("remote_scan_unavailable",remote_scan),("remote_update_unavailable",remote_update)):
        require(status in m.body and message in m.body, "action result shape changed")
        replace(p,rule,m,f'''    new-instance v0, {m.ret}
    invoke-direct {{v0}}, Ljava/lang/Object;-><init>()V
    const/4 v1, -0x3
    iput v1, v0, {status}
    const-string v1, "{POLICY}"
    iput-object v1, v0, {message}
    return-object v0''')

    require(not (p.targets & witnesses.keys()), "changed method overlaps preserved semantic witness")
    p.witnesses = [witnesses[k] for k in sorted(witnesses)]
    p.notes = ["Guard service and permission checks retained; scans complete as unavailable, never clean.",
               "Modern scan -2; modern update -1; legacy scan -1/null; legacy update item 2 and task -1.",
               "Cloud /risk/scan and reviewed antivirus rule/database callers stop before payload/network work.",
               "Legacy package-event database scan is skipped; its void Binder transaction only acknowledges receipt.",
               "Existing databases remain on disk; no device/runtime validation is claimed.",
               "SecurityCenter upper UI cancellation is implemented by its separate scanning extension."]
    return p


def apply(decoded: Path, tree=None) -> dict:
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for Guard scanning")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / ".privacy-guard-scanning-state.json"
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid scanning state: {error}") from error
        require(state.get("version") == VERSION and state.get("profile") == PROFILE and state.get("package") == PACKAGE, "Scanning state version/profile/package mismatch")
        saved = state.get("changes")
        require(isinstance(saved,list) and saved, "Scanning state has no changes")
        seen = set()
        restored = []
        try:
            for item in saved:
                identity = item.get("identity")
                require(identity not in seen, "Duplicate scanning state identity")
                seen.add(identity)
                method = tree.by_id.get(identity)
                require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"), "Scanning state method missing/moved")
                require(method.text == item.get("after"), f"Patched scanning body differs: {identity}")
                require(isinstance(item.get("before"),str), "Missing scanning semantic evidence")
                restored.append((method, method.text))
                tree.set_method_text(method, item["before"])
                require(method.identity == identity, "Scanning state prototype changed")
            plan = build(tree)
            require(plan.changes == saved and plan.notes == state.get("notes") and plan.witnesses == state.get("witnesses"), "Scanning state no longer matches full semantic plan")
            return _result(PROFILE,saved,plan.notes,"already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = build(tree)
    edits = {}
    for item in plan.changes:
        m = tree.by_id[item["identity"]]
        edits.setdefault(m.path,[]).append((m.start,m.end,item["after"]))
    outputs = {}
    for path,replacements in edits.items():
        text = tree.files[path]
        for start,end,replacement in sorted(replacements,reverse=True):
            text = text[:start]+replacement+text[end:]
        outputs[path] = text
    for path,text in outputs.items():
        path.write_text(text,encoding="utf-8",newline="\n")
        if not own_tree:
            tree.update_file(path, text)
    state = {"version":VERSION,"profile":PROFILE,"package":PACKAGE,"changes":plan.changes,
             "notes":plan.notes,"witnesses":plan.witnesses}
    state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf-8",newline="\n")
    return _result(PROFILE,plan.changes,plan.notes,"patched")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded",type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(apply(args.decoded),ensure_ascii=False,indent=2))
    except PatchError as error:
        parser.exit(2,f"REVIEW REQUIRED: {error}\n")
