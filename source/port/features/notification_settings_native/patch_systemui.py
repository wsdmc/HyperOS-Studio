#!/usr/bin/env python3
"""Patch the existing More-menu launch by semantic ownership, not lambda number."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import (class_file, edit_method, install_helpers, iter_smali_files, methods, one, record, smali_roots)

ROW = "Lcom/android/systemui/statusbar/notification/row/MiuiNotificationMenuRow;"
ORIGINAL = ("Lcom/miui/systemui/notification/NotificationSettingsHelper;"
            "->startAppNotificationSettings(Landroid/content/Context;Ljava/lang/String;"
            "Ljava/lang/String;ILjava/lang/String;)V")
HELPER = ("Lcom/android/romcompat/SystemUiNotificationSettings;->open(Ljava/lang/Object;"
          "Landroid/content/Context;Ljava/lang/String;ILjava/lang/String;)Z")


def identify_listener(decoded):
    row = class_file(decoded, ROW[1:-1] + ".smali")
    body = one(methods(row.read_text(), "createMenuViews(Z)V"), "menu creation").group()
    assignment = one(re.finditer(r"iput-object ([vp]\d+), p0, " + re.escape(ROW)
                     + r"->mInfoItem:", body), "info item assignment")
    item = assignment[1]
    calls = list(re.finditer(r"invoke-virtual \{" + item + r", ([vp]\d+)\}, "
                           + re.escape(ROW[:-1] + "$MiuiNotificationMenuItem;")
                           + r"->setOnClickListener\(Landroid/view/View\$OnClickListener;\)V",
                           body[:assignment.start()]))
    if not calls:
        raise RuntimeError("Info item has no known click listener")
    click = calls[-1]
    instances = list(re.finditer(r"new-instance " + click[1] + r", (L[^\s]+;)",
                                body[:click.start()]))
    if not instances:
        raise RuntimeError("Cannot resolve info item listener class")
    listener = class_file(decoded, instances[-1][1][1:-1] + ".smali")
    return row, listener


def transform(body):
    if HELPER in body:
        return body
    count = one(re.finditer(r"(?m)^    \.locals (\d+)$", body), "listener locals")
    local_count = int(count[1])
    # Adding a local must not change absolute-v aliases of parameter registers.
    if any(int(n) >= local_count for n in re.findall(r"\bv(\d+)\b", body)):
        raise RuntimeError("Listener uses parameter aliases; explicit adaptation required")
    if local_count > 13:
        raise RuntimeError("Listener registers need a range-form adaptation")
    launch = one(re.finditer(r"(?m)^    invoke-static \{([^}]+)\}, "
                            + re.escape(ORIGINAL) + "$", body), "stock settings launch")
    args = [a.strip() for a in launch[1].split(",")]
    if len(args) != 5:
        raise RuntimeError("Unexpected stock settings launch arguments")
    row_load = one(re.finditer(r"iget-object ([vp]\d+), p0, L[^\s]+;->[^:]+:"
                              + re.escape(ROW), body[:launch.start()]), "captured menu row")
    row_reg = row_load[1]
    for required in ("MiuiBaseNotifUtil;->isHybrid", "ClickMoreEvent;", "->getUserContext()",
                     "->onShadeActivityTransition()", "->animExitModal$default", "->collapseRunnable:"):
        if required not in body:
            raise RuntimeError("Missing stock menu behavior: " + required)
    scratch = "v" + str(local_count)
    call_args = ", ".join([row_reg, args[0], args[1], args[3], args[4]])
    injected = ("    invoke-static {" + call_args + "}, " + HELPER + "\n\n"
                "    move-result " + scratch + "\n\n"
                "    if-nez " + scratch + ", :rom_channel_settings_opened\n\n"
                + launch.group() + "\n\n    :rom_channel_settings_opened")
    result = body[:launch.start()] + injected + body[launch.end():]
    return result[:count.start()] + "    .locals " + str(local_count + 1) + result[count.end():]


def patch(session, payload, report):
    session, payload, report = Path(session), Path(payload), Path(report)
    decoded = session / "decoded"
    row, listener = identify_listener(decoded)
    payload_roots = smali_roots(payload)
    payload_files = iter_smali_files(payload_roots)
    helper_files = [
        p for p in payload_files
        if p.name.startswith("SystemUiNotificationSettings")
        and p.parent.as_posix().endswith("/com/android/romcompat")
    ]
    if not helper_files:
        raise RuntimeError("SystemUI helper payload is absent")
    if any("NotificationSettings.smali" == p.name for p in payload_files):
        raise RuntimeError("Use the dedicated SystemUI payload, not the Settings helper build")
    before = listener.read_text()
    after = edit_method(before, "onClick(Landroid/view/View;)V", transform)
    # Validate all patch contracts before mutating the session.
    record(session, listener, before, after, report)
    install_helpers(session, listener, payload, report)
    report.mkdir(parents=True, exist_ok=True)
    result = {"status": "patched" if before != after else "already_patched",
              "listener": str(listener.relative_to(decoded)),
              "menu": str(row.relative_to(decoded)),
              "scope": "channel shortcut with original launch fallback; stock render and blockability policy retained",
              "low_importance": "stock heads-up <4 and pulse <3 suppression retained; no after-render list mutation",
              "manage_all": "global isBlockable override and forced-list removal excluded"}
    (report / "systemui-notifications.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=Path)
    parser.add_argument("payload", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(patch(args.session, args.payload, args.report)))


if __name__ == "__main__":
    main()
