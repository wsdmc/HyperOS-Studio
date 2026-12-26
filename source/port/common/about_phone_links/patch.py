"""Configure the two existing About phone link cards in a shared Settings session."""
from pathlib import Path
import argparse
import json
import re
import subprocess
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import METHOD, edit_method, one, record

MARKER = "ROMCOMPAT_ABOUT_LINK_CARD"
FIELDS = {"author_title", "author_summary", "author_url", "group_title", "group_url"}


def config(path):
    value = json.loads(Path(path).read_text())
    if set(value) != FIELDS:
        raise ValueError("About phone configuration fields changed")
    for key, text in value.items():
        if not isinstance(text, str) or not text.strip() or len(text) > 400 or any(ord(c) < 32 for c in text):
            raise ValueError("Invalid About phone value: " + key)
        if key.endswith("_url"):
            url = urlsplit(text)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("Expected a public HTTPS link: " + key)
    return value


def literal(text):
    return json.dumps(text, ensure_ascii=True)


def signature(body):
    return body.splitlines()[0].split()[-1]


def symbol(body, kind, name):
    return one(set(re.findall(r"L[^;\s]+;->" + re.escape(name) + r":I", body)), kind + "/" + name)


def classify(text):
    marked = re.findall(r'^\.field private static final ' + MARKER + r':Ljava/lang/String; = "([^"\n]+)"$', text, re.M)
    if marked:
        role, init, refresh = one(marked, "About phone marker").split("|")
        if role not in ("author", "group"):
            raise ValueError("Invalid About phone role")
        return role, init, refresh
    if '"micare_expiry_time"' in text and '"micare_link"' in text and "->my_device_guarantee:I" in text:
        role, title = "author", "my_device_guarantee"
    elif "->device_mall_card_title_new:I" in text and '"native_equity"' in text and '"com.xiaomi.shop"' in text:
        role, title = "group", "device_mall_card_title_new"
    else:
        return None
    if ".super Landroid/widget/FrameLayout;" not in text or ".implements Landroid/view/View$OnClickListener;" not in text:
        raise ValueError("About phone card hierarchy changed")
    bodies = [m.group() for m in METHOD.finditer(text)]
    init = one([body for body in bodies if "->" + title + ":I" in body and "->inflate(" in body], role + " card initialization")
    refresh = ""
    if role == "group":
        matches = [body for body in bodies if "->setVisibility(I)V" in body and
                   re.search(r"invoke-static \{[^}]+\}, L[^;]+;->\S+\(Landroid/content/Context;J\)Z", body)]
        refresh = signature(one(matches, "benefit expiry visibility method"))
        if not refresh.endswith("()V"):
            raise ValueError("Benefit visibility signature changed")
    if not signature(init).endswith("()V"):
        raise ValueError("Card initialization signature changed")
    one([body for body in bodies if signature(body) == "onClick(Landroid/view/View;)V"], role + " click callback")
    return role, signature(init), refresh


def initialize(body, role, values):
    layout = symbol(body, "layout", "my_device_info_item")
    title = symbol(body, "id", "title")
    summary = symbol(body, "id", "summary")
    result = body.splitlines()[0] + "\n    .locals 3\n\n"
    result += f"""    invoke-virtual {{p0}}, Landroid/view/View;->getContext()Landroid/content/Context;
    move-result-object v0
    invoke-static {{v0}}, Landroid/view/LayoutInflater;->from(Landroid/content/Context;)Landroid/view/LayoutInflater;
    move-result-object v0
    sget v1, {layout}
    const/4 v2, 0x1
    invoke-virtual {{v0, v1, p0, v2}}, Landroid/view/LayoutInflater;->inflate(ILandroid/view/ViewGroup;Z)Landroid/view/View;
    invoke-virtual {{p0, p0}}, Landroid/view/View;->setOnClickListener(Landroid/view/View$OnClickListener;)V
    sget v0, {title}
    invoke-virtual {{p0, v0}}, Landroid/view/View;->findViewById(I)Landroid/view/View;
    move-result-object v0
    check-cast v0, Landroid/widget/TextView;
    const-string/jumbo v1, {literal(values[role + '_title'])}
    invoke-virtual {{v0, v1}}, Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V
    sget v0, {summary}
    invoke-virtual {{p0, v0}}, Landroid/view/View;->findViewById(I)Landroid/view/View;
    move-result-object v0
    check-cast v0, Landroid/widget/TextView;
"""
    if role == "author":
        result += f"""    const-string/jumbo v1, {literal(values['author_summary'])}
    invoke-virtual {{v0, v1}}, Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V
    const/4 v1, 0x1
    invoke-virtual {{v0, v1}}, Landroid/widget/TextView;->setSingleLine(Z)V
    sget-object v1, Landroid/text/TextUtils$TruncateAt;->END:Landroid/text/TextUtils$TruncateAt;
    invoke-virtual {{v0, v1}}, Landroid/widget/TextView;->setEllipsize(Landroid/text/TextUtils$TruncateAt;)V
    const/4 v1, 0x0
    invoke-virtual {{v0, v1}}, Landroid/view/View;->setVisibility(I)V
"""
    else:
        result += "    const/16 v1, 0x8\n    invoke-virtual {v0, v1}, Landroid/view/View;->setVisibility(I)V\n"
    result += "    const/4 v0, 0x0\n    invoke-virtual {p0, v0}, Landroid/view/View;->setVisibility(I)V\n    return-void\n.end method"
    return result


def click(body, url):
    return body.splitlines()[0] + f"""
    .locals 4

    invoke-virtual {{p0}}, Landroid/view/View;->getContext()Landroid/content/Context;
    move-result-object v0
    const-string/jumbo v1, {literal(url)}
    invoke-static {{v1}}, Landroid/net/Uri;->parse(Ljava/lang/String;)Landroid/net/Uri;
    move-result-object v1
    new-instance v2, Landroid/content/Intent;
    const-string/jumbo v3, "android.intent.action.VIEW"
    invoke-direct {{v2, v3, v1}}, Landroid/content/Intent;-><init>(Ljava/lang/String;Landroid/net/Uri;)V
    :rom_about_open
    invoke-virtual {{v0, v2}}, Landroid/content/Context;->startActivity(Landroid/content/Intent;)V
    :rom_about_open_end
    .catch Landroid/content/ActivityNotFoundException; {{:rom_about_open .. :rom_about_open_end}} :rom_about_no_handler
    return-void
    :rom_about_no_handler
    move-exception v0
    const-string/jumbo v1, "RomAboutPhone"
    const-string/jumbo v2, "No activity can open configured link"
    invoke-static {{v1, v2, v0}}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
    return-void
.end method"""


def transform(text, values):
    selected = classify(text)
    if selected is None:
        raise ValueError("Not an About phone link card")
    role, init, refresh = selected
    after = edit_method(text, init, lambda body: initialize(body, role, values))
    after = edit_method(after, "onClick(Landroid/view/View;)V", lambda body: click(body, values[role + "_url"]))
    if refresh:
        after = edit_method(after, refresh, lambda body: body.splitlines()[0] + "\n    .locals 1\n\n"
                            "    const/4 v0, 0x0\n    invoke-virtual {p0, v0}, Landroid/view/View;->setVisibility(I)V\n"
                            "    return-void\n.end method")
    if MARKER not in text:
        end = one(re.finditer(r"(?m)^\.super [^\n]+", after), "card superclass").end()
        marker = f'\n\n.field private static final {MARKER}:Ljava/lang/String; = "{role}|{init}|{refresh}"'
        after = after[:end] + marker + after[end:]
    return after, {"role": role, "initialization": init, "refresh": refresh,
                   "url": values[role + "_url"], "title": values[role + "_title"]}


def patch(session, report, config_path):
    session, report = Path(session), Path(report)
    values = config(config_path)
    decoded = session / "decoded"
    roots = sorted(decoded.glob("smali*"))
    if not roots:
        raise ValueError("Missing decoded Settings session")
    command = ["rg", "-l", "micare_expiry_time|device_mall_card_title_new|" + MARKER, "-g", "*.smali", *map(str, roots)]
    found = subprocess.run(command, text=True, encoding="utf-8", errors="replace", capture_output=True)
    if found.returncode not in (0, 1):
        raise ValueError("Settings semantic scan failed: " + found.stderr)
    selected = {}
    for name in found.stdout.splitlines():
        path = Path(name)
        text = path.read_text()
        identity = classify(text)
        if identity:
            if identity[0] in selected:
                raise ValueError("Ambiguous About phone card: " + identity[0])
            selected[identity[0]] = (path, text)
    if set(selected) != {"author", "group"}:
        raise ValueError("Expected both About phone cards before modification")
    changes = []
    # Compute and validate both transformations before editing either card.
    for role in ("author", "group"):
        path, before = selected[role]
        after, row = transform(before, values)
        if transform(after, values)[0] != after:
            raise ValueError("About phone patch is not idempotent")
        row.update(path=path.relative_to(decoded).as_posix(), changed=before != after)
        changes.append((path, before, after, row))
    for path, before, after, _ in changes:
        record(session, path, before, after, report)
    result = {"cards": [row for _, _, _, row in changes], "config": values,
              "resources_arsc_changed": False, "manifest_changed": False,
              "external_links_open_only_on_tap": True}
    report.mkdir(parents=True, exist_ok=True)
    (report / "about-phone-links.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("config_path", type=Path)
    args = parser.parse_args()
    try:
        patch(**vars(args))
    except (ValueError, RuntimeError, OSError, json.JSONDecodeError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
