"""SecurityCenter antivirus scheduling and honest unavailable UI.

Only decoded candidates are writable. Every repeat rechecks full method bodies
and rebuilds the semantic plan from recorded original bodies. No APK execution,
signing, hashing, network request, or deletion is performed here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import Tree, Plan, PatchError, require, annotations, _manifest_package, _result

VERSION = 1
PROFILE = "security-scan-scheduling"
PACKAGE = "com.miui.securitycenter"
STATE = ".privacy-security-scan-scheduling-state.json"
CTX = "Landroid/content/Context;"
JOB = "Landroid/app/job/JobScheduler;"
SERVICE = "Lcom/miui/securityscan/scanner/compat/VirusScanService;"


def _one(items, rule):
    items = list(items)
    require(len(items) == 1, f"{rule}: expected 1 candidate, found {len(items)}")
    return items[0]


def _resolve_virus_scan_service(tree):
    methods = tree.by_owner.get(SERVICE, ())
    require(bool(methods), "VirusScanService interface missing")
    scan = _one(
        [m for m in methods
         if "abstract" in m.head.split()
         and re.fullmatch(r"L[^;]+;Ljava/util/concurrent/Executor;Landroid/os/CancellationSignal;L[^;]+;", m.params)
         and re.fullmatch(r"L[^;]+;", m.ret)],
        "virus-scan-service-call",
    )
    updater = _one(
        [m for m in methods
         if not m.static and "public" in m.head.split()
         and m.params == ""
         and re.fullmatch(r"L(?!java/|android/)[^;]+;", m.ret)],
        "virus-scan-updater-getter",
    )
    return scan.identity, updater.identity


def replace_body(plan, rule, method, code, locals_count, action):
    new = f".method {method.head}\n    .locals {locals_count}\n\n" + annotations(method.body) + code + ".end method"
    plan.add(rule, method, new, action)


def cancel_job(plan, rule, method, job_id):
    require(method.static and method.params.startswith(CTX), f"{rule}: static Context entry required")
    require(JOB + "->schedule(Landroid/app/job/JobInfo;)I" in method.calls, f"{rule}: scheduler evidence missing")
    require(re.search(r"\bconst(?:/\w+)?\s+[vp]\d+,\s*" + re.escape(hex(job_id)) + r"\b", method.body), f"{rule}: reviewed job id missing")
    replace_body(plan, rule, method,
        '    const-string v0, "jobscheduler"\n\n'
        '    invoke-virtual {p0, v0}, Landroid/content/Context;->getSystemService(Ljava/lang/String;)Ljava/lang/Object;\n\n'
        '    move-result-object v0\n\n'
        '    check-cast v0, Landroid/app/job/JobScheduler;\n\n'
        '    if-eqz v0, :done\n\n'
        f'    const v1, {hex(job_id)}\n\n'
        '    invoke-virtual {v0, v1}, Landroid/app/job/JobScheduler;->cancel(I)V\n\n'
        '    :done\n    return-void\n', 2, f"cancel antivirus job {job_id}; never schedule")


def build(tree):
    p = Plan(tree)
    scan_call, updater_call = _resolve_virus_scan_service(tree)
    scan_owner = "Lcom/miui/antivirus/service/VirusScanJobService;"
    update_owner = "Lcom/miui/antivirus/service/VirusAutoUpdateJobService;"
    schedule_rules = [
        ("cleaning-schedule", scan_owner, ("schedule cleaning job.",), CTX, 210601),
        ("one-time-schedule", scan_owner, ("one_time_job_scan_packages",), CTX + "Ljava/util/List;", 210600),
        ("idle-schedule", scan_owner, ("schedule idle third party scan job.",), CTX, 210620),
        ("periodic-schedule", scan_owner, ("schedule periodic cleaning job.",), CTX, 210610),
        ("virus-update-schedule", update_owner, ("setVirusUpdateJob() result",), CTX, 99),
    ]
    for rule, owner, strings, params, job_id in schedule_rules:
        cancel_job(p, rule, tree.one(rule, owner=owner, strings=strings, params=params, ret="V", static=True), job_id)
    for rule, owner, strings in [
        ("scan-job-start", scan_owner, ("do one-time work.", "do cleaning work.", "do third party scan work.")),
        ("update-job-start", update_owner, ("NOT IN FBE MODE", "onStartJob:")),
    ]:
        m = tree.one(rule, owner=owner, strings=strings, params="Landroid/app/job/JobParameters;", ret="Z", name="onStartJob", superclass="Landroid/app/job/JobService;")
        p.stub(rule, m, "false")

    # Preserve asynchronous callback context: replace the existing EngineUpdate
    # runnable body, while its outer thread scheduling entry remains unchanged.
    outer = tree.one("engine-update-entry", strings=("EngineUpdate",), ret="V", calls=("Lcom/miui/common/utils/g;->c(Ljava/lang/Runnable;Ljava/lang/String;)V",))
    match = re.fullmatch(r"(L[^;]+;)", outer.params)
    require(match, "engine update callback prototype changed")
    callback = match[1]
    worker = tree.one("engine-update-worker", name="run", params="", ret="V", calls=(updater_call, SERVICE + "->release()V", callback + "->a(I)V"))
    callback_fields = re.findall(r"iget-object\s+([vp]\d+),\s*p0,\s*(L[^\s]+;->[\w$]+:" + re.escape(callback) + r")", worker.body)
    fields = {field for _, field in callback_fields}
    require(len(fields) == 1, "engine update callback field ambiguous")
    require(callback + "->b(ILjava/lang/String;)V" in tree.by_id, "engine item callback missing")
    replace_body(p, "engine-update-failed", worker,
        f"    iget-object v0, p0, {next(iter(fields))}\n\n"
        "    if-eqz v0, :done\n\n"
        "    const/4 v1, 0x2\n\n"
        '    const-string v2, ""\n\n'
        f"    invoke-interface {{v0, v1, v2}}, {callback}->b(ILjava/lang/String;)V\n\n"
        f"    invoke-interface {{v0, v1}}, {callback}->a(I)V\n\n"
        "    :done\n    return-void\n", 3, "asynchronous failed item then failed completion; no provider binding")

    worker_scan = tree.one("systemcheck-existing-unavailable", strings=("VirusScan service not ready", "SystemCheckManager startScan run()"), calls=(scan_call,), ret="V")
    worker_params = re.fullmatch(r"Ljava/util/Map;Z(L[^;]+;)(L[^;]+;)ZILjava/lang/String;", worker_scan.params)
    require(worker_params is not None, "systemcheck unavailable worker prototype changed")
    sys_callback, scan_type = worker_params[1], worker_params[2]
    not_ready = re.search(
        r'"VirusScan service not ready"\s+'
        r'invoke-static \{[^}]+\}, Landroid/util/Log;->e\(Ljava/lang/String;Ljava/lang/String;\)I\s+'
        r'invoke-interface \{p3\}, (' + re.escape(sys_callback) + r'->\w+\(\)V)\s+'
        r'invoke-interface \{p3\}, (' + re.escape(sys_callback) + r'->\w+\(\)V)',
        worker_scan.body,
    )
    require(not_ready is not None, "systemcheck not-ready callback sequence changed")
    cb_start, cb_cancel = not_ready[1], not_ready[2]
    require(cb_start != cb_cancel and cb_start in tree.by_id and cb_cancel in tree.by_id,
            "systemcheck callback methods missing or ambiguous")
    manager = tree.one("systemcheck-virus-entry", owner=worker_scan.owner,
                       strings=("SystemCheckManager return because network not allowed", "SysCheck"),
                       params=f"Z{sys_callback}ZLjava/util/Map;Ljava/lang/String;{scan_type}I", ret="V")
    require(worker_scan.identity != manager.identity, "systemcheck worker/entry unexpectedly same")
    replace_body(p, "systemcheck-virus-cancel", manager,
        "    if-eqz p2, :done\n\n"
        f"    invoke-interface {{p2}}, {cb_start}\n\n"
        f"    invoke-interface {{p2}}, {cb_cancel}\n\n"
        "    :done\n    return-void\n", 0, "existing start/cancel contract; no app enumeration, scan, or completion state")
    tree.one("preserve-system-config-scan", strings=("scanSystemConfig start", "scanSystemConfig end"), name="run", ret="V")

    k_owner = "Lcom/miui/securityscan/scanner/k;"
    require(k_owner in tree.classes, "SecurityManager class missing")
    k_singletons = re.findall(r"^\.field [^\n]*\bstatic\b[^\n]* ([\w$]+:" + re.escape(k_owner) + r")\s*$",
                              tree.files[tree.classes[k_owner][0]], re.M)
    require(len(k_singletons) == 1, "SecurityManager static singleton field changed")
    k_ctx_get = tree.one("scanner-k-context-getter", owner=k_owner, static=True, params=k_owner, ret=CTX)

    continuation = tree.one("home-virus-continuation", strings=("startScanSystemApps onFinishScan isAntivirusSafe:", "startScanSystemApps onFinishScan add virusscanmodel to risklist"), params="I", ret="V")
    require("Lcom/miui/securityscan/scanner/ScoreManager;->W()V" in continuation.calls and "Lcom/miui/securityscan/scanner/ScoreManager;->P()V" in continuation.calls, "home scan score update evidence changed")
    before = continuation.text
    first = re.search(r"    iget-object p1, p0, (?P<field>L[^\s]+;->[\w$]+:Lcom/miui/securityscan/scanner/k;)\n", before)
    branch = re.search(r"    iget-boolean p1, p0, L[^\s]+;->[\w$]+:Z\n", before)
    require(first is not None and branch is not None and first.start() < branch.start(), "home prediction branch changed")
    after = before[:first.start()] + before[branch.start():]
    classification = after.index("    invoke-static {}, Lcom/miui/securityscan/scanner/ScoreManager;->k()Lcom/miui/securityscan/scanner/ScoreManager;")
    risk_log = after.index('"startScanSystemApps onFinishScan add virusscanmodel to risklist"', classification)
    marker = "    iget-object v0, p0, " + first["field"]
    resume = after.index(marker, risk_log)
    # The removed block contains only virus classification and its private
    # labels. Keep the preexisting queue termination and other-check resume.
    removed = after[classification:resume]
    require("->C()Z" in removed and "VirusScanModel;" in removed and "->M(Ljava/util/List;)V" in removed, "home virus-only block changed")
    toast = (
        f"    iget-object v0, p0, {first['field']}\n\n"
        f"    invoke-static {{v0}}, {k_ctx_get.identity}\n\n"
        "    move-result-object v0\n\n"
        '    const-string v1, "病毒扫描已停用；当前检查不包含病毒扫描。 Virus scan disabled; excluded from this check."\n\n'
        "    const/4 v2, 0x1\n\n"
        "    invoke-static {v0, v1, v2}, Landroid/widget/Toast;->makeText(Landroid/content/Context;Ljava/lang/CharSequence;I)Landroid/widget/Toast;\n\n"
        "    move-result-object v0\n\n"
        "    invoke-virtual {v0}, Landroid/widget/Toast;->show()V\n\n"
    )
    after = after[:classification] + toast + after[resume:]
    p.add("home-no-new-virus-result", continuation, after, "finish queue/continue other checks; no virus score or classification update; foreground notice")

    main = "Lcom/miui/antivirus/activity/MainActivity;"
    create = tree.one("virus-main-create", owner=main, name="onCreate", params="Landroid/os/Bundle;", ret="V", calls=("Lmiuix/appcompat/app/AppCompatActivity;->onCreate(Landroid/os/Bundle;)V", "Lmiuix/appcompat/app/AppCompatActivity;->setContentView(Landroid/view/View;)V"))
    replace_body(p, "virus-main-unavailable", create,
        "    const/4 v0, 0x0\n\n"
        "    invoke-super {p0, v0}, Lmiuix/appcompat/app/AppCompatActivity;->onCreate(Landroid/os/Bundle;)V\n\n"
        '    const-string v0, "病毒扫描已停用 / Virus scanning disabled"\n\n'
        "    invoke-virtual {p0, v0}, Landroid/app/Activity;->setTitle(Ljava/lang/CharSequence;)V\n\n"
        "    new-instance v0, Landroid/widget/TextView;\n\n"
        "    invoke-direct {v0, p0}, Landroid/widget/TextView;-><init>(Landroid/content/Context;)V\n\n"
        '    const-string v1, "病毒扫描已停用。未执行扫描，无法据此判断设备安全。可返回上一页或从菜单进入设置。\\n\\nVirus scanning is disabled. No scan was performed; device safety has not been assessed. Go back or open Settings from the menu."\n\n'
        "    invoke-virtual {v0, v1}, Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V\n\n"
        "    const/high16 v1, 0x41900000\n\n"
        "    invoke-virtual {v0, v1}, Landroid/widget/TextView;->setTextSize(F)V\n\n"
        "    const/16 v1, 0x11\n\n"
        "    invoke-virtual {v0, v1}, Landroid/widget/TextView;->setGravity(I)V\n\n"
        "    const/16 v1, 0x20\n\n"
        "    invoke-virtual {v0, v1, v1, v1, v1}, Landroid/view/View;->setPadding(IIII)V\n\n"
        "    invoke-virtual {p0, v0}, Lmiuix/appcompat/app/AppCompatActivity;->setContentView(Landroid/view/View;)V\n\n"
        "    return-void\n", 2, "explicit no-scan UI; null saved state prevents restoring an active scan fragment; back/settings remain")
    new_intent = tree.one("virus-main-new-intent", owner=main, name="onNewIntent", params="Landroid/content/Intent;", ret="V", calls=("Landroidx/activity/ComponentActivity;->onNewIntent(Landroid/content/Intent;)V", "Landroid/app/Activity;->setIntent(Landroid/content/Intent;)V"))
    replace_body(p, "virus-main-stop-reentry", new_intent,
        "    invoke-super {p0, p1}, Landroidx/activity/ComponentActivity;->onNewIntent(Landroid/content/Intent;)V\n\n"
        "    invoke-virtual {p0, p1}, Landroid/app/Activity;->setIntent(Landroid/content/Intent;)V\n\n"
        "    return-void\n", 0, "retain lifecycle and intent; no scan fragment or result-page creation")

    pay = _one(
        [m for m in tree.callers_of.get(scan_call, ())
         if not m.static and m.ret == "V" and re.fullmatch(r"\[Ljava/lang/String;L[^;]+;I?", m.params)],
        "pay-virus-subscan",
    )
    pay_sig = re.fullmatch(r"\[Ljava/lang/String;(L[^;]+;)(I?)", pay.params)
    require(pay_sig is not None, "pay-virus-subscan prototype changed")
    pay_cb, pay_gen = pay_sig[1], pay_sig[2]
    if not pay_gen:
        pay_fail = _one([c for c in pay.calls if c.startswith(pay_cb + "->") and c.endswith("()V")],
                        "pay-virus-callback-fail")
        require(f"invoke-interface {{p2}}, {pay_fail}" in pay.body, "pay unavailable callback invoke missing")
        pay_invoke = f"    invoke-interface {{p2}}, {pay_fail}\n\n"
    else:
        pay_helper = _one(
            [tree.by_id[c] for c in pay.calls
             if c in tree.by_id and tree.by_id[c].owner == pay.owner and not tree.by_id[c].static
             and tree.by_id[c].params == pay_cb + "I" and tree.by_id[c].ret == "V"],
            "pay-virus-subscan-complete",
        )
        require(f"invoke-direct {{p0, p2, p3}}, {pay_helper.identity}" in pay.body,
                "pay unavailable helper invoke missing")
        pay_cb_voids = [c for c in pay_helper.calls if c.startswith(pay_cb + "->") and c.endswith("()V")]
        require(len(pay_cb_voids) == 2 and all(c in tree.by_id for c in pay_cb_voids),
                "pay subscan helper no longer dispatches subcheck/round completion callbacks")
        pay_invoke = f"    invoke-direct {{p0, p2, p3}}, {pay_helper.identity}\n\n"
    replace_body(p, "pay-virus-unavailable", pay,
        "    if-eqz p2, :done\n\n"
        + pay_invoke +
        "    :done\n    return-void\n", 0, "existing unavailable subcheck completion; other payment checks remain")
    finish = tree.one("pay-result-ui", strings=("onScanFinish", "background security scan: RiskPriority =", "com.miui.safepay.SHOW_WARNING_DIALOG"), ret="V", params="")
    pattern = re.compile(r"(?P<branch>    if-lez (?P<risk>[vp]\d+), (?P<safe>:[\w]+)\n)(?P<positive>\s*const/4 (?P<status>[vp]\d+), 0x3\n\s*goto (?P<join>:[\w]+)\n)(?P<safe_block>\s*(?P=safe)\n\s*iget-boolean[^\n]+\n\s*if-eqz[^\n]+\n\s*const/4 (?P=status), 0x4\n\s*goto (?P=join)\n\s*:[\w]+\n\s*const/4 (?P=status), 0x2\n)(?P<join_block>\s*(?P=join)\n)")
    hits = list(pattern.finditer(finish.text))
    require(len(hits) == 1, "payment safe/risk status branch changed")
    hit = hits[0]
    warning = re.search(r"(?P<label>:[\w]+)\n\s*iget (?P<reg>[vp]\d+), p0, (?P<field>L[^\s]+;->[\w$]+:I)\n\s*if-lez (?P=reg),", finish.text[hit.end():])
    require(warning is not None, "payment risk-warning continuation missing")
    # Skip the status bar entirely when no positive risk is known. Preserve
    # status 3 and every original warning-dialog instruction for real risks.
    replacement = f"    if-lez {hit['risk']}, {warning['label']}\n" + hit["positive"] + hit["join_block"]
    changed = finish.text[:hit.start()] + replacement + finish.text[hit.end():]
    changed = changed.replace('"onScanFinish"', '"payment checks finished; antivirus scan disabled"')
    p.add("pay-no-false-safe", finish, changed, "suppress unscanned safe status 2/4; preserve risk status 3 and warnings")

    osbot = tree.one("osbot-virus-entry", strings=("scanFull: needs to connect to the internet to be able to provide virus scanning features.", "scanFull: Use of this feature requires a license agreement for the third-party engine."), params=CTX, ret="Lcom/miui/securitycenter/osbot/appfunctions/AppResult;", static=True)
    error_call = "Lcom/miui/securitycenter/osbot/appfunctions/AppResult;->error(Ljava/lang/String;)Lcom/miui/securitycenter/osbot/appfunctions/AppResult;"
    require(error_call in osbot.calls, "OSBot error contract missing")
    replace_body(p, "osbot-virus-disabled", osbot,
        '    const-string v0, "Virus scanning is disabled. No scan was performed; device safety has not been assessed."\n\n'
        f"    invoke-static {{v0}}, {error_call}\n\n"
        "    move-result-object v0\n\n    return-object v0\n", 1, "explicit AppResult.error before collecting apps")
    p.notes.extend([
        "Antivirus jobs 99, 210600, 210601, 210610, 210620 are canceled at scheduling entries; existing deliveries return false synchronously. Job 99's antivirus/URL/rule work is never launched.",
        "Manual engine updates keep their asynchronous worker context and emit failed item 2 (empty engine) then finished 2, without provider bind or success timestamp.",
        "Homepage antivirus uses existing start/cancel callback; its downstream continuation closes queues without new virus score/classification, and shows a foreground exclusion notice. Other checks remain. Dedicated virus UI states no scan was performed and restores no scan fragment. OSBot returns an error.",
        "Payment virus subcheck ends through its existing unavailable path. No safe status 2 or 4 is emitted; genuine risk status 3 and warning dialogs, root/WiFi checks, IME and AppOps protection remain.",
        "No resource, manifest, XSOF, signing or platform permission changes. Installer error callbacks close their flow but its original upper layer may treat missing results as no virus object; no installer UI guarantee is claimed here.",
    ])
    return p


def apply(decoded: Path, tree=None) -> dict:
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong manifest package for scan scheduling")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / STATE
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid scan scheduling state: {error}") from error
        require(state.get("version") == VERSION and state.get("profile") == PROFILE and state.get("package") == PACKAGE, "Scan scheduling state identity mismatch")
        saved = state.get("changes")
        require(isinstance(saved, list) and saved, "Scan scheduling state has no changes")
        seen = set()
        restored = []
        try:
            for item in saved:
                identity = item.get("identity")
                require(identity not in seen, f"Duplicate state identity: {identity}")
                seen.add(identity)
                method = tree.by_id.get(identity)
                require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"), f"State method missing/moved: {identity}")
                require(method.text == item.get("after"), f"Patched body differs: {identity}")
                require(isinstance(item.get("before"), str), f"Original evidence missing: {identity}")
                restored.append((method, method.text))
                tree.set_method_text(method, item["before"])
                require(method.identity == identity, f"State prototype changed: {identity}")
            plan = build(tree)
            require(plan.changes == saved and plan.notes == state.get("notes"), "State differs from full scan scheduling semantic plan")
            return _result(PROFILE, saved, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = build(tree)
    require(plan.changes, "Empty scan scheduling patch")
    edits = {}
    for item in plan.changes:
        method = tree.by_id[item["identity"]]
        edits.setdefault(method.path, []).append((method.start, method.end, item["after"]))
    outputs = {}
    for path, replacements in edits.items():
        value = tree.files[path]
        for start, end, replacement in sorted(replacements, reverse=True):
            value = value[:start] + replacement + value[end:]
        outputs[path] = value
    for path, value in outputs.items():
        path.write_text(value, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, value)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE, "changes": plan.changes, "notes": plan.notes}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(apply(args.decoded), ensure_ascii=False, indent=2))
    except PatchError as error:
        parser.exit(2, f"REVIEW REQUIRED: {error}\n")
