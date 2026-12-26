"""Apply only reviewed C17 account linkage fallbacks; reject semantic drift."""
from pathlib import Path
import importlib.util
import json
import re
import sys

HERE = Path(__file__).resolve().parent

def parser(port):
    sys.path.insert(0, str(Path(port) / "tools"))
    spec = importlib.util.spec_from_file_location(
        "account_semantics", HERE.parent / "wallet/semantics.py")
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value

def patch(session, report, port):
    from_path = Path(session)
    decoded = from_path / "decoded"
    semantics = parser(port)
    from native_smali import METHOD, one, record
    rules = json.loads((HERE / "rules.json").read_text())["rules"]
    # Index definitions, including duplicate detection, before writing anything.
    classes = {}
    for path in decoded.glob("smali*/**/*.smali"):
        text = path.read_text()
        cls = one(re.findall(r"(?m)^\.class[^\n]* (L[^ \n]+;)$", text),
                  "account class declaration")
        if cls in classes:
            raise ValueError("Duplicate account class: " + cls)
        classes[cls] = (path, text)
    plans = []
    proof = []
    for rule in rules:
        if rule["class"] not in classes:
            raise ValueError("Missing account patch class: " + rule["class"])
        path, before = classes[rule["class"]]
        method = one((m for m in METHOD.finditer(before)
                      if m.group().splitlines()[0].split()[-1] == rule["method"]),
                     "account patch method")
        code = semantics.method_code(method.group())
        if code == semantics.method_code(rule["after"]):
            after = before
        elif code == semantics.method_code(rule["before"]):
            after = before[:method.start()] + rule["after"] + before[method.end():]
        else:
            raise ValueError("Account method changed: " + rule["class"] + "->" + rule["method"])
        plans.append((path, before, after))
        proof.append({k: rule[k] for k in ("class", "method", "reason")})
    for path, before, after in plans:
        record(from_path, path, before, after, Path(report))
    result = {
        "changed_classes": sum(before != after for _, before, after in plans),
        "rules": proof, "provider_or_authentication_code_changed": False,
        "vendor_jar_loaded": False, "global_identity_changed": False}
    Path(report).mkdir(parents=True, exist_ok=True)
    (Path(report) / "patch.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
