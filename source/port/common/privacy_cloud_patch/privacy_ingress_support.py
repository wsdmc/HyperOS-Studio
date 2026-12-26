"""Shared fail-closed method contracts and replay for the two ingress patches."""
from __future__ import annotations
import json
import re
from pathlib import Path
from patch_profiles import Tree, require, PatchError, _manifest_package, _result
from fresh_evidence import canonical


def normalize(methods):
    """Normalize private symbols and debug data, preserving register geometry.

    Wide values and invoke/range use implicit registers. Encounter-order local
    renaming would make changed argument mappings look equivalent, so retain
    canonical v numbers and local allocation exactly. Reviewed future versions
    may rename private symbols, not silently alter register relationships.
    """
    classes, members, output = {}, {}, []
    stable = ("Landroid/", "Ljava/", "Ljavax/", "Lvendor/", "Lcom/xiaomi/", "Lcom/miui/", "Lorg/")
    def owner_name(owner):
        if owner.startswith(stable):
            return owner
        if owner not in classes:
            classes[owner] = f"Lprivate/C{len(classes)};"
        return classes[owner]
    for index, method in enumerate(methods):
        owner_name(method.owner)
        members[(method.owner, "method", method.name)] = f"method{index}"
    def member_name(match):
        owner, name, delimiter = match.groups()
        if owner.startswith(stable) or name.startswith("<"):
            return match[0]
        kind = "method" if delimiter == "(" else "field"
        key = (owner, kind, name)
        if key not in members:
            members[key] = kind + str(len(members))
        return owner + "->" + members[key] + delimiter
    for index, method in enumerate(methods):
        lines = []
        for line in canonical(method.text):
            if line.startswith(".method "):
                line = re.sub(r"[^\s(]+(?=\()", f"method{index}", line, count=1)
            pieces = re.split(r'("(?:\\.|[^"\\])*")', line)
            for part in range(0, len(pieces), 2):
                value = re.sub(r"(L[^;\s]+;)->([^\s(:]+)([(:])", member_name, pieces[part])
                value = re.sub(r"L[^;\s]+;", lambda m: owner_name(m[0]), value)
                pieces[part] = value
            lines.append("".join(pieces))
        output.append("\n".join(lines))
    return output


def _slot_matches(actual, expected):
    if isinstance(expected, str):
        return actual == expected
    return (isinstance(expected, list) and bool(expected)
            and all(isinstance(item, str) for item in expected)
            and actual in expected)


def check_contract(key, methods):
    path = Path(__file__).with_name("ingress_contracts.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    require(data.get("schema") == 1 and key in data["contracts"], "Missing ingress semantic contract")
    expected = data["contracts"][key]
    actual = normalize(methods)
    require(len(actual) == len(expected) and all(_slot_matches(a, e) for a, e in zip(actual, expected)),
            key + ": current instruction/control-flow contract changed")


def witness(method):
    return {"class": method.owner, "signature": method.signature, "exact": method.text}


def prepend(method, code, *, locals_needed=3, label="privacy_ingress_original"):
    """Insert before all original instructions without shifting any registers."""
    params = re.findall(r"\[*L[^;]+;|\[*[ZBCSIFJD]", method.params)
    slots = sum(2 if p in ("J", "D") else 1 for p in params) + (not method.static)
    alloc = re.search(r"^\s*\.(locals|registers) (\d+)\s*$", method.body, re.M)
    require(alloc is not None, "Ingress register allocation missing")
    local_count = int(alloc[2]) - (slots if alloc[1] == "registers" else 0)
    require(local_count >= locals_needed, "Ingress has insufficient entry scratch registers")
    require(":" + label not in method.body and "privacy_ingress_" not in method.body,
            "Ingress prefix collision or missing prior evidence")
    # Apktool emits annotations before code irrespective of where they were
    # authored. Place the prefix after all initial metadata so strict fresh
    # decode comparison sees exactly the same ordering, without weakening it.
    insertion = method.text.index(method.body) + alloc.end()
    annotation_depth = 0
    for line in method.text[insertion:].splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(".annotation "):
            annotation_depth += 1
        if annotation_depth:
            if stripped == ".end annotation":
                annotation_depth -= 1
            insertion += len(line)
            continue
        if not stripped or stripped.startswith(("#", ".param ", ".end param", ".line ",
                ".local ", ".end local ", ".restart local ", ".prologue", ".epilogue")):
            insertion += len(line)
            continue
        break
    require(annotation_depth == 0, "Unterminated ingress metadata annotation")
    return method.text[:insertion] + "\n\n" + code + "\n    :" + label + "\n" + method.text[insertion:]


def apply_module(module, decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == module.PACKAGE, "Wrong package for " + module.PROFILE)
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / module.STATE
    require(not state_path.is_symlink(), "Ingress state cannot be a symlink")
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            raise PatchError("Invalid ingress state: " + str(error)) from error
        require(isinstance(state, dict) and state.get("version") == module.VERSION
                and state.get("package") == module.PACKAGE and state.get("profile") == module.PROFILE,
                "Ingress state identity mismatch")
        changes = state.get("changes")
        require(isinstance(changes, list) and len(changes) == module.TARGET_COUNT,
                "Incomplete ingress change set")
        seen = set()
        restored = []
        try:
            for item in changes:
                method = tree.by_id.get(item.get("identity"))
                require(method is not None and method.identity not in seen
                        and method.path.relative_to(decoded).as_posix() == item.get("file")
                        and method.text == item.get("after"), "Current ingress body differs")
                seen.add(method.identity)
                require(isinstance(item.get("before"), str), "Ingress original evidence missing")
                restored.append((method, method.text))
                tree.set_method_text(method, item["before"])
                require(method.identity == item["identity"], "Ingress evidence prototype changed")
            plan = module.build(tree)
            require(plan.changes == changes and plan.notes == state.get("notes")
                    and plan.witnesses == state.get("witnesses"), "Ingress semantic replay differs")
            return _result(module.PROFILE, plan.changes, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                for method, after_text in restored:
                    tree.set_method_text(method, after_text)
    plan = module.build(tree)
    require(len(plan.changes) == module.TARGET_COUNT, "Unexpected ingress target count")
    edits = {}
    for item in plan.changes:
        method = tree.by_id[item["identity"]]
        require(not method.path.is_symlink(), "Ingress target cannot be a symlink")
        edits.setdefault(method.path, []).append((method.start, method.end, item["after"]))
    for path, replacements in edits.items():
        text = tree.files[path]
        for start, end, after in sorted(replacements, reverse=True):
            text = text[:start] + after + text[end:]
        path.write_text(text, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, text)
    state = {"version": module.VERSION, "profile": module.PROFILE, "package": module.PACKAGE,
             "changes": plan.changes, "notes": plan.notes, "witnesses": plan.witnesses}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return _result(module.PROFILE, plan.changes, plan.notes, "patched")
