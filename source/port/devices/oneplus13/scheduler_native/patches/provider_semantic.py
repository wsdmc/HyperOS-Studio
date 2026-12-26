"""Remove a redundant base-provider declaration, retaining its delegating subtype.

Only edits AndroidManifest.xml in the supplied decoded APK. Does not build/sign.
Provider/class names are discovered from shared authorities and smali inheritance.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

A = "{http://schemas.android.com/apk/res/android}"
QUERY = "query(Landroid/net/Uri;[Ljava/lang/String;Ljava/lang/String;[Ljava/lang/String;Ljava/lang/String;)Landroid/database/Cursor;"
PROVIDER_BLOCK = re.compile(r"<provider\b[^>]*?/>|<provider\b[^>]*>.*?</provider\s*>", re.S)


class Unsupported(ValueError):
    pass


def canonical(node, omit_name=False):
    attrs = tuple(sorted((k, v) for k, v in node.attrib.items()
                         if not (omit_name and k == A + "name")))
    return node.tag, attrs, (node.text or "").strip(), tuple(canonical(c) for c in node)


def full_name(name, package):
    if name.startswith("."):
        return package + name
    return name if "." in name else package + "." + name


def smali_class(decoded, name):
    relative = Path(*name.split(".")).with_suffix(".smali")
    found = [root / relative for root in decoded.glob("smali*") if (root / relative).is_file()]
    if len(found) != 1:
        raise Unsupported(f"Expected one smali definition for {name}; found {len(found)}")
    body = found[0].read_text(encoding="utf-8")
    superclass = re.search(r"^\.super (L[^;]+;)$", body, re.M)
    if not superclass:
        raise Unsupported(f"Missing superclass: {name}")
    return found[0], body, superclass.group(1)


def delegates_query(body, base_descriptor):
    methods = re.findall(r"^\.method ([^\n]+)\n(.*?)^\.end method\s*$", body, re.M | re.S)
    overrides = [(header.split()[-1], code) for header, code in methods
                 if " static " not in " " + header + " " and " constructor " not in " " + header + " "
                 and " private " not in " " + header + " "]
    if len(overrides) != 1 or overrides[0][0] != QUERY:
        return False
    code = overrides[0][1]
    # Ignore debug directives and annotations, but reject control-flow paths that
    # could bypass the parent's query or substitute its result.
    code = re.sub(r"(?m)^\s*\.annotation\b.*?^\s*\.end annotation[^\n]*", "", code, flags=re.S)
    instructions = [line.split("#", 1)[0].strip() for line in code.splitlines()]
    instructions = [line for line in instructions if line and not line.startswith(".")]
    if any(line.startswith((":", "if-", "goto", "packed-switch", "sparse-switch", "throw", "return"))
           for line in instructions[:-1]):
        return False
    if len(instructions) < 3:
        return False
    call, result, ret = instructions[-3:]
    wanted = re.escape(base_descriptor + "->" + QUERY)
    args = r"(?:invoke-super/range\s+\{p0\s*\.\.\s*p5\}|invoke-super\s+\{p0,\s*p1,\s*p2,\s*p3,\s*p4,\s*p5\})"
    move = re.fullmatch(r"move-result-object\s+([vp]\d+)", result)
    return bool(re.fullmatch(args + r",\s*" + wanted, call)
                and move and ret == "return-object " + move.group(1))


def analyze(decoded):
    manifest = decoded / "AndroidManifest.xml"
    raw = manifest.read_bytes()
    text = raw.decode("utf-8")
    root = ET.fromstring(text)
    providers = root.findall("./application/provider")
    groups = collections.defaultdict(list)
    for i, provider in enumerate(providers):
        for authority in provider.get(A + "authorities", "").split(";"):
            if authority:
                groups[authority].append(i)
    duplicate_groups = {key: members for key, members in groups.items() if len(members) > 1}
    report = {"status": "unchanged", "providers_before": len(providers), "providers_after": len(providers),
              "duplicate_authorities_before": duplicate_groups, "changes": [], "changed_entries": []}
    if not duplicate_groups:
        report["duplicate_authorities_after"] = {}
        return raw, report
    removals = set()
    handled = set()
    for authority, members in duplicate_groups.items():
        group_key = tuple(members)
        if group_key in handled:
            continue
        handled.add(group_key)
        if len(members) != 2:
            raise Unsupported(f"Authority {authority} has {len(members)} registrations")
        first, second = (providers[index] for index in members)
        if canonical(first, True) != canonical(second, True):
            raise Unsupported(f"Shared authority {authority} has different permissions/attributes/entry filters")
        names = [full_name(p.get(A + "name", ""), root.get("package", "")) for p in (first, second)]
        definitions = [smali_class(decoded, name) for name in names]
        candidates = []
        for child, base in ((0, 1), (1, 0)):
            descriptor = "L" + names[base].replace(".", "/") + ";"
            if definitions[child][2] == descriptor and delegates_query(definitions[child][1], descriptor):
                candidates.append((child, base))
        if len(candidates) != 1:
            raise Unsupported(f"Shared authority {authority} has no unique delegating-subclass match")
        child, base = candidates[0]
        removals.add(members[base])
        report["changes"].append({
            "authority": authority, "kept_provider": names[child], "removed_registration": names[base],
            "kept_smali": str(definitions[child][0].relative_to(decoded)),
            "base_smali_unchanged": str(definitions[base][0].relative_to(decoded)),
            "basis": "same authority/permissions/filters; direct subclass; sole public override delegates query and returns parent result",
            "kept_registration_preceded_removed": members[child] < members[base],
        })
    # Preserve every byte outside the removed XML declaration, including other
    # patches and formatting; do not serialize the complete manifest through ET.
    blocks = list(PROVIDER_BLOCK.finditer(text))
    if len(blocks) != len(providers):
        raise Unsupported("XML source spans do not match parsed provider declarations")
    spans = []
    for index in sorted(removals):
        match = blocks[index]
        wrapper = '<manifest xmlns:android="http://schemas.android.com/apk/res/android">' + match.group() + '</manifest>'
        if canonical(ET.fromstring(wrapper)[0]) != canonical(providers[index]):
            raise Unsupported("XML source span does not match target declaration")
        start, end = match.span()
        line_start = text.rfind("\n", 0, start) + 1
        if not text[line_start:start].strip():
            start = line_start
        if text[end:end + 2] == "\r\n":
            end += 2
        elif text[end:end + 1] == "\n":
            end += 1
        spans.append((start, end))
    after = text
    for start, end in reversed(spans):
        after = after[:start] + after[end:]
    new_root = ET.fromstring(after)
    new_providers = new_root.findall("./application/provider")
    expected = [canonical(p) for index, p in enumerate(providers) if index not in removals]
    if [canonical(p) for p in new_providers] != expected:
        raise Unsupported("Unexpected change to other provider declarations")
    counts = collections.Counter(a for p in new_providers for a in p.get(A + "authorities", "").split(";") if a)
    after_duplicates = {a: n for a, n in counts.items() if n > 1}
    if after_duplicates:
        raise Unsupported(f"Unresolved duplicate authorities: {after_duplicates}")
    report.update(status="patched", providers_after=len(new_providers),
                  duplicate_authorities_after=after_duplicates,
                  all_other_provider_declarations_unchanged=True,
                  changed_entries=["AndroidManifest.xml"])
    report["diff"] = "".join(difflib.unified_diff(text.splitlines(True), after.splitlines(True),
                                                fromfile="before/AndroidManifest.xml", tofile="after/AndroidManifest.xml"))
    return after.encode("utf-8"), report


def patch(decoded, report_dir=None, session=None):
    decoded = Path(decoded)
    result, report = analyze(decoded)
    if report["status"] == "patched":
        (decoded / "AndroidManifest.xml").write_bytes(result)
    if session is not None:
        # The selected-entry manifest must survive a rerun after the XML is patched.
        selected = Path(session) / "changed.entries"
        entries = selected.read_text().splitlines() if selected.exists() else []
        if "AndroidManifest.xml" not in entries:
            entries.append("AndroidManifest.xml")
            selected.write_text("\n".join(entries) + "\n", encoding="utf-8")
    if report_dir is not None:
        report_dir = Path(report_dir)
        report_dir.mkdir(parents=True, exist_ok=True)
        diff = report.pop("diff", "")
        (report_dir / "provider.patch").write_text(diff, encoding="utf-8", newline="")
        (report_dir / "provider-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    parser.add_argument("--report-dir", type=Path)
    parser.add_argument("--session", type=Path, help="Optional upstream APK session; add AndroidManifest.xml to changed.entries")
    args = parser.parse_args()
    try:
        report = patch(args.decoded, args.report_dir, args.session)
    except (Unsupported, ET.ParseError) as error:
        parser.exit(2, f"Manifest semantic match failed: {error}\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
