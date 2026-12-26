"""Select FindDevice's existing NONE credential mode without Xiaomi TZ emulation."""
from pathlib import Path
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_smali import METHOD, class_file, entry_for, one, record, rg_smali_files, smali_roots

# These diagnostics identify the original credential implementations after the
# selector's owner, method, fallback field and DEX positions have been obfuscated.
UNION_DIAGNOSTICS = (
    "mDeviceCredentialManagerNoTZ.updateDeviceCredential did nothing. ",
    "Device credential never update to null. ",
)
SERVICE_DIAGNOSTICS = (
    "SecurityDeviceCredentialService",
    "isThisDeviceSupported START&END ",
)
STATIC_SELECTOR = re.compile(
    r"(?m)^\s*invoke-static(?:/range)? \{\s*\}, "
    r"(?P<owner>L[^\s;]+;)->(?P<signature>[^\s(]+\(\)(?P<enum>L[^\s;]+;))\s*$"
)


def _signature(body):
    return body.splitlines()[0].rsplit(" ", 1)[1]


def _has_strings(text, values):
    return all('"' + value + '"' in text for value in values)


def _instructions(body):
    # Fail on unrecognized control flow or annotations; only debug line metadata
    # and register declarations may vary without changing the selector semantics.
    ignored = (".method ", ".locals ", ".registers ", ".line ")
    return [
        line.strip() for line in body.splitlines()
        if line.strip()
        and not line.strip().startswith(ignored)
        and line.strip() != ".end method"
    ]


def _enum_is_supported(text, enum):
    if not re.search(r"(?m)^\.class\b[^\n]*\benum " + re.escape(enum) + r"$", text):
        return False
    if not re.search(r"(?m)^\.super Ljava/lang/Enum;$", text):
        return False
    for value in ("NONE", "TZ"):
        declaration = r"(?m)^\.field\b[^\n]*\bstatic\b[^\n]*\benum " + value + ":" + re.escape(enum) + r"$"
        if not re.search(declaration, text) or not _has_strings(text, (value,)):
            return False
    return True


def _compares_tz(body, ref, enum):
    code = _instructions(body)
    for index, line in enumerate(code):
        if not re.fullmatch(r"invoke-static(?:/range)? \{\s*\}, " + re.escape(ref), line):
            continue
        if index + 3 >= len(code):
            continue
        result = re.fullmatch(r"move-result-object ([vp]\d+)", code[index + 1])
        tz = re.fullmatch(r"sget-object ([vp]\d+), " + re.escape(enum) + r"->TZ:" + re.escape(enum), code[index + 2])
        if not result or not tz or result[1] == tz[1]:
            continue
        # The union initializes unrelated boolean registers before its comparison.
        for branch in code[index + 3:index + 7]:
            if re.fullmatch(r"if-(?:eq|ne) " + result[1] + ", " + tz[1] + r", :[A-Za-z0-9_]+", branch):
                return True
            write = re.match(r"(?:const(?:/\w+)?|move(?:-\w+)?(?:/\w+)?) ([vp]\d+),", branch)
            if not write or write[1] in (result[1], tz[1]):
                break
    return False


def _selector_state(body, owner, enum):
    header = body.splitlines()[0]
    if " static " not in header or not _signature(body).endswith("()" + enum):
        return None
    registers = re.findall(r"(?m)^\s*\.(?:locals|registers) (\d+)\s*$", body)
    if len(registers) != 1:
        return None
    code = _instructions(body)
    if len(code) == 2:
        none = re.fullmatch(r"sget-object (v\d+), " + re.escape(enum) + r"->NONE:" + re.escape(enum), code[0])
        if none and code[1] == "return-object " + none[1] and int(registers[0]) > int(none[1][1:]):
            return "already-none"
        return None
    if len(code) != 8:
        return None
    sdk = re.fullmatch(r"sget (v\d+), Landroid/os/Build\$VERSION;->SDK_INT:I", code[0])
    threshold = re.fullmatch(r"const(?:/16)? (v\d+), (?:0x1d|29)", code[1])
    branch = re.fullmatch(r"if-lt (v\d+), (v\d+), (:[A-Za-z0-9_]+)", code[2])
    tz = re.fullmatch(r"sget-object (v\d+), " + re.escape(enum) + r"->TZ:" + re.escape(enum), code[3])
    fallback = re.fullmatch(r"sget-object (v\d+), " + re.escape(owner) + r"->([^\s:]+):" + re.escape(enum), code[6])
    if not all((sdk, threshold, branch, tz, fallback)):
        return None
    if sdk[1] == threshold[1] or (branch[1], branch[2]) != (sdk[1], threshold[1]):
        return None
    if code[4] != "return-object " + tz[1] or code[5] != branch[3] or code[7] != "return-object " + fallback[1]:
        return None
    if max(int(x[1:]) for x in (sdk[1], threshold[1], tz[1], fallback[1])) >= int(registers[0]):
        return None
    return "stock-sdk29-tz"


def locate(decoded):
    """Find one selector using enum, code shape and both credential caller paths."""
    decoded = Path(decoded)
    unions = []
    services = []
    seeds = ['"' + UNION_DIAGNOSTICS[0] + '"', '"' + SERVICE_DIAGNOSTICS[1] + '"']
    for path in rg_smali_files(smali_roots(decoded), seeds, fixed=True):
        text = path.read_text()
        if _has_strings(text, UNION_DIAGNOSTICS):
            unions.append((path, text))
        if _has_strings(text, SERVICE_DIAGNOSTICS):
            services.extend((path, method.group()) for method in METHOD.finditer(text)
                            if _has_strings(method.group(), SERVICE_DIAGNOSTICS))
    if not unions or not services:
        raise RuntimeError("FindDevice credential union/service diagnostics missing")
    candidates = []
    seen = set()
    for service_path, service in services:
        for call in STATIC_SELECTOR.finditer(service):
            owner, signature, enum = call["owner"], call["signature"], call["enum"]
            ref = owner + "->" + signature
            if ref in seen or not _compares_tz(service, ref, enum):
                continue
            seen.add(ref)
            union_callers = [
                (path, _signature(method.group()))
                for path, text in unions for method in METHOD.finditer(text)
                if _compares_tz(method.group(), ref, enum)
            ]
            if not union_callers:
                continue
            enum_path = class_file(decoded, enum[1:-1] + ".smali")
            if not _enum_is_supported(enum_path.read_text(), enum):
                continue
            path = class_file(decoded, owner[1:-1] + ".smali")
            text = path.read_text()
            method = one((m for m in METHOD.finditer(text) if _signature(m.group()) == signature),
                         "FindDevice credential selector definition")
            state = _selector_state(method.group(), owner, enum)
            if state:
                candidates.append({
                    "path": path, "text": text, "method": method,
                    "owner": owner, "signature": signature, "enum": enum, "state": state,
                    "union_callers": [(str(p.relative_to(decoded)), sig) for p, sig in union_callers],
                    "service_caller": [str(service_path.relative_to(decoded)), _signature(service)],
                })
    return one(candidates, "FindDevice semantic SDK29/TZ credential selector")


def patch(session, report):
    """Patch an existing apk_patcher session; no payload, signing or version edits."""
    session, report = Path(session), Path(report)
    decoded = session / "decoded"
    match = locate(decoded)  # All ambiguity/shape checks finish before writes.
    method = match["method"]
    before = match["text"]
    changed = match["state"] != "already-none"
    if changed:
        replacement = (
            method.group().splitlines()[0] + "\n"
            "    .locals 1\n\n"
            "    sget-object v0, " + match["enum"] + "->NONE:" + match["enum"] + "\n\n"
            "    return-object v0\n"
            ".end method"
        )
        after = before[:method.start()] + replacement + before[method.end():]
        record(session, match["path"], before, after, report)
    result = {
        "feature": "finddevice_notz_native",
        "selector": match["owner"] + "->" + match["signature"],
        "enum": match["enum"],
        "entry": entry_for(match["path"], decoded),
        "before": match["state"], "after": "NONE", "changed": changed,
        "union_callers": match["union_callers"], "service_caller": match["service_caller"],
        "version_changed": False, "permissions_changed": False, "new_signature": False,
        "behavior": "Use existing NoTZ credential management; TZ service reports unsupported.",
        "limits": "Does not create hardware FID or validate account/server provisioning.",
    }
    report.mkdir(parents=True, exist_ok=True)
    (report / "finddevice-notz.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result
