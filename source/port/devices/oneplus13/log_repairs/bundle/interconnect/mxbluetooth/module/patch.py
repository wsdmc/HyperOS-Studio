"""Locate both Mx service lifecycles in this input; patch only their ownership."""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
HELPER = "Lorg/op13/repairs/MxBindingOwnership;"
BIND = "Landroid/content/Context;->bindService(Landroid/content/Intent;Landroid/content/ServiceConnection;I)Z"
HBIND = HELPER + "->bind(Landroid/content/Context;Landroid/content/Intent;Landroid/content/ServiceConnection;I)Z"
CLAIM = HELPER + "->claim(Landroid/content/ServiceConnection;Ljava/lang/Runnable;)Landroid/content/Context;"
FAILURE_RELEASE = HELPER + "->releaseAfterFailure(Landroid/content/Context;Landroid/content/ServiceConnection;Ljava/lang/Throwable;)V"
UNBIND = "Landroid/content/Context;->unbindService(Landroid/content/ServiceConnection;)V"
HUNBIND = HELPER + "->release(Landroid/content/Context;Landroid/content/ServiceConnection;)V"
ACTIONS = ("miui.bluetooth.mible.BluetoothHeadsetService", "miui.bluetooth.mible.MiuiNearbyApiService")


def load_native(port):
    spec = importlib.util.spec_from_file_location("mx_native_smali", Path(port) / "tools/native_smali.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def descriptor(text):
    return re.search(r"(?m)^\.class\b.* (L\S+;)$", text)[1]


def signature(body):
    return body.splitlines()[0].rsplit(" ", 1)[1]


def synchronized(body):
    header, rest = body.split("\n", 1)
    if " synchronized " not in header:
        header = header.rsplit(" ", 1)[0] + " synchronized " + signature(body)
    return header + "\n" + rest


def member(native, body, register, kind, before):
    rows = [row for row in native.semantic_rows(body) if row[0] < before]
    for _, _, row in reversed(rows):
        match = re.fullmatch(r"iget-object " + register + r", ([vp]\d+), (L\S+;->\S+:" + re.escape(kind) + ")", row)
        if match:
            return match[2]
        if re.match(r"(?:move[^ ]*|const[^ ]*|[is]get[^ ]*|new-instance) " + register + r"(?:,|$)", row):
            raise RuntimeError("Cannot trace member operand " + register)
    raise RuntimeError("Missing member source for " + register)


def _find_rg():
    runtime_root = os.environ.get("OP13_RUNTIME_ROOT")
    if runtime_root:
        candidate = Path(runtime_root) / "tools" / "bin" / ("rg.exe" if os.name == "nt" else "rg")
        if candidate.is_file():
            return str(candidate)
    return shutil.which("rg")


def locate(native, decoded):
    decoded_path = Path(decoded)
    smali_dirs = sorted(
        entry.path
        for entry in os.scandir(decoded_path)
        if entry.name.startswith("smali") and entry.is_dir(follow_symlinks=False)
    )
    needles = tuple('"' + action + '"' for action in ACTIONS)
    candidates = []
    rg = _find_rg()
    used_rg = False
    if rg and smali_dirs:
        proc = subprocess.run(
            [rg, "-l", "--fixed-strings", "--no-ignore", "--hidden", "-g", "*.smali", "--", needles[0], *smali_dirs],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode in (0, 1):
            used_rg = True
            for raw_line in sorted(line for line in proc.stdout.splitlines() if line):
                path = Path(raw_line)
                text = path.read_text(encoding="utf-8")
                if all(needle in text for needle in needles):
                    candidates.append((path, text))
    if not used_rg and smali_dirs:
        needle_bytes = tuple(n.encode("utf-8") for n in needles)
        stack = list(reversed(smali_dirs))
        while stack:
            current = stack.pop()
            sub_dirs = []
            for entry in os.scandir(current):
                if entry.is_dir(follow_symlinks=False):
                    sub_dirs.append(entry.path)
                elif entry.name.endswith(".smali") and entry.is_file(follow_symlinks=False):
                    with open(entry.path, "rb") as stream:
                        raw = stream.read()
                    if all(nb in raw for nb in needle_bytes):
                        candidates.append((Path(entry.path), raw.decode("utf-8")))
            sub_dirs.sort(reverse=True)
            stack.extend(sub_dirs)
        candidates.sort(key=lambda item: item[0])
    path, text = native.one(candidates, "MxBluetooth two-service lifecycle owner")
    owner = descriptor(text)
    all_methods = [m.group() for m in native.METHOD.finditer(text)]
    pairs = []
    for action in ACTIONS:
        bind = native.one([body for body in all_methods if '"' + action + '"' in body and (BIND in body or HBIND in body)], action)
        row = native.one([row for row in native.semantic_rows(bind) if row[2].endswith(", " + BIND) or row[2].endswith(", " + HBIND)], "service bind call")
        call = re.fullmatch(r"invoke-(virtual|static) \{([vp]\d+), ([vp]\d+), ([vp]\d+), ([vp]\d+)\}, (.+)", row[2])
        if not call:
            raise RuntimeError("Unsupported service bind operand layout")
        if (call[1], call[6]) not in [("virtual", BIND), ("static", HBIND)]:
            raise RuntimeError("Service bind opcode/reference mismatch")
        context = member(native, bind, call[2], "Landroid/content/Context;", row[0])
        connection = member(native, bind, call[4], "Landroid/content/ServiceConnection;", row[0])
        unbind = native.one([body for body in all_methods if connection in body and (UNBIND in body or HUNBIND in body)], "matching service cleanup")
        if signature(bind).split("(", 1)[1] != ")V" or signature(unbind).split("(", 1)[1] != ")V":
            raise RuntimeError("Unsupported lifecycle method signature")
        if ".catch Ljava/lang/Exception;" not in bind or "Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I" not in unbind:
            raise RuntimeError("Original lifecycle error handling changed")
        pairs.append({"action": action, "bind": bind, "unbind": unbind, "context": context, "connection": connection})
    if pairs[0]["connection"] == pairs[1]["connection"] or pairs[0]["context"] != pairs[1]["context"]:
        raise RuntimeError("Expected independent connections with the same original Context")
    cleanup = native.one([body for body in all_methods if all(owner + "->" + signature(p["unbind"]) in body for p in pairs)], "shared lifecycle cleanup caller")
    if cleanup.count("->unregisterReceiver(") != 1:
        raise RuntimeError("Shared clear lifecycle structure changed")
    return path, text, owner, pairs, cleanup


def normalized(native, body):
    layout = native.register_layout(body)
    result = []
    names = {"v" + str(layout["locals"]): "this"}
    code = native.canonical_code(body)
    executable = [index for index, row in enumerate(code) if not row.startswith(".catch")]
    positions = {index: sum(prior < index for prior in executable) for index in range(len(code) + 1)}
    handlers = {}
    for row in code:
        match = re.fullmatch(r"(\.catch \S+|\.catchall) \{@i(\d+) \.\. @i(\d+)\} @i(\d+)", row)
        if match:
            for index in executable:
                if int(match[2]) <= index < int(match[3]):
                    handler = (match[1], positions[int(match[4])])
                    selected = handlers.setdefault(index, [])
                    if handler not in selected:
                        selected.append(handler)
        elif row.startswith(".catch"):
            raise RuntimeError("Unknown exception range syntax")
    for index in executable:
        row = re.sub(r"@i(\d+)", lambda m: "@i" + str(positions[int(m[1])]), code[index])
        parts = native._code_segments(row)
        for n in range(0, len(parts), 2):
            def remap(m):
                physical = "v" + str(int(m[2]) + (layout["locals"] if m[1] == "p" else 0))
                if physical not in names:
                    names[physical] = "r" + str(len(names))
                return names[physical]
            parts[n] = native._REGISTER.sub(remap, parts[n])
        row = "".join(parts)
        if index in handlers:
            selected = handlers[index]
            if any(kind == ".catchall" for kind, _ in selected[:-1]):
                raise RuntimeError("Catchall precedes typed exception handler")
            row += " #handlers=" + repr(selected)
        result.append(row)
    return result


def make_unbind(native, pair, owner):
    original = pair["unbind"]
    tags = set(re.findall(r"sget-object [vp]\d+, (L\S+;->\S+:Ljava/lang/String;)", original))
    tag = native.one(tags, "cleanup log tag")
    messages = set(re.findall(r'const-string(?:/jumbo)? [vp]\d+, "([^"\n]+: )"', original))
    message = native.one(messages, "cleanup failure message")
    remote = [row for row in native.semantic_rows(original) if row[2].startswith("invoke-interface ") and "->unregister(" in row[2]]
    binder = callback = callback_flag = unregister = None
    if pair["action"] == ACTIONS[0]:
        call = native.one(remote, "headset callback unregister")
        args = re.fullmatch(r"invoke-interface \{([vp]\d+), ([vp]\d+), ([vp]\d+)\}, (L\S+;->unregister\(.+\)V)", call[2])
        if not args:
            raise RuntimeError("Unknown callback unregister signature")
        binder_type = args[4].split("->", 1)[0]
        binder = member(native, original, args[1], binder_type, call[0])
        fields = set(re.findall(r"iget-object [vp]\d+, [vp]\d+, (" + re.escape(owner) + r"->\S+:L\S+;)", original)) - {binder, pair["connection"], pair["context"]}
        callback = native.one(fields, "headset callback field")
        unregister = args[4]
        # The existing disconnected callback also resets this readiness flag.
        all_text = pair["owner_text"]
        callback_flag = native.one(re.findall(r"(?m)^\.field[^\n]* (\S+:Z)$", all_text), "headset callback registration flag")
    elif remote:
        raise RuntimeError("Nearby cleanup unexpectedly unregisters a callback")
    code = f""".method private {signature(original)}
    .locals 5

    iget-object v0, p0, {pair['connection']}
    new-instance v1, {runner_descriptor(pair)}
    invoke-direct {{v1, p0}}, {runner_descriptor(pair)}-><init>({owner})V
    invoke-static {{v0, v1}}, {CLAIM}
    move-result-object v4
    if-nez v4, :owned
    return-void

    :owned
"""
    if binder:
        code += f"""    iget-object v1, p0, {binder}
    if-eqz v1, :release
    :try_start_callback
    iget-object v2, p0, {callback}
    const/4 v3, 0x0
    invoke-interface {{v1, v2, v3}}, {unregister}
    :try_end_callback
    .catch Ljava/lang/Exception; {{:try_start_callback .. :try_end_callback}} :callback_error
    goto :release

    :callback_error
    move-exception v1
    sget-object v2, {tag}
    const-string v3, "{message}"
    invoke-static {{v2, v3, v1}}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    :release
    .catchall {{:try_start_callback .. :release}} :callback_fatal
    const/4 v1, 0x0
    iput-object v1, p0, {binder}
    iput-boolean v1, p0, {owner}->{callback_flag}
"""
    code += f"""    :try_start_unbind
    invoke-static {{v4, v0}}, {HUNBIND}
    :try_end_unbind
    .catch Ljava/lang/Exception; {{:try_start_unbind .. :try_end_unbind}} :unbind_error
    return-void

    :unbind_error
    move-exception v0
    sget-object v1, {tag}
    const-string v2, "{message}"
    invoke-static {{v1, v2, v0}}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
    return-void
"""
    if binder:
        code += f"""
    :callback_fatal
    move-exception v1
    const/4 v2, 0x0
    iput-object v2, p0, {binder}
    iput-boolean v2, p0, {owner}->{callback_flag}
    invoke-static {{v4, v0, v1}}, {FAILURE_RELEASE}
    throw v1
"""
    code += ".end method"
    return code


def runner_descriptor(pair):
    return "Lorg/op13/repairs/MxCleanup" + ("Headset" if pair["action"] == ACTIONS[0] else "Nearby") + ";"


def bridge_signature(pair, owner):
    return "op13Cleanup" + ("Headset" if pair["action"] == ACTIONS[0] else "Nearby") + "(" + owner + ")V"


def cleanup_bridge(pair, owner):
    return f""".method public static synthetic {bridge_signature(pair, owner)}
    .locals 0
    invoke-direct {{p0}}, {owner}->{signature(pair['unbind'])}
    return-void
.end method"""


def cleanup_runner(pair, owner):
    runner = runner_descriptor(pair)
    return f""".class public final {runner}
.super Ljava/lang/Object;
.implements Ljava/lang/Runnable;
.field private final owner:{owner}

.method public constructor <init>({owner})V
    .locals 0
    invoke-direct {{p0}}, Ljava/lang/Object;-><init>()V
    iput-object p1, p0, {runner}->owner:{owner}
    return-void
.end method

.method public run()V
    .locals 1
    iget-object v0, p0, {runner}->owner:{owner}
    invoke-static {{v0}}, {owner}->{bridge_signature(pair, owner)}
    return-void
.end method
"""


def validate_stock(native, pair, owner):
    # A method replacement is supported only for the complete known stock flow.
    # Names/descriptors/registers/labels are current-input values, not anchors.
    name = "headset" if pair["action"] == ACTIONS[0] else "nearby"
    expected = (HERE / "templates" / (name + ".smali")).read_text()
    actual = pair["unbind"]
    template_owner = descriptor((HERE / "templates/owner.txt").read_text())
    expected = expected.replace(template_owner, owner).replace(template_owner[:-1] + "$", owner[:-1] + "$")
    expected = expected.replace("unbindBluetoothHeadsetService()V" if name == "headset" else "unbindMiuiNearbyService()V", signature(actual))
    # Trace and consistently rename member references by declared role/type.
    def fields(body):
        return set(re.findall(re.escape(owner) + r"->\S+:\S+", body))
    old_fields, new_fields = fields(expected), fields(actual)
    mapping = {}
    for old in old_fields:
        kind = old.split(":", 1)[1]
        options = [new for new in new_fields if new.split(":", 1)[1] == kind]
        # Inner callback implementation class may be renamed with its owner.
        if kind.startswith(owner[:-1] + "$"):
            options = [new for new in new_fields if new.split(":", 1)[1].startswith(owner[:-1] + "$")]
        mapping[old] = native.one(options, "stock cleanup member role " + kind)
    for old, new in sorted(mapping.items(), key=lambda x: -len(x[0])):
        expected = expected.replace(old, new)
    if normalized(native, expected) != normalized(native, actual):
        raise RuntimeError("Unknown cleanup control flow or additional side effects: " + signature(actual))


def validate_helper(native, decoded, payload):
    sources = list(Path(payload).glob("smali*/org/op13/repairs/*.smali"))
    expected_names = {path.name for path in sources}
    actual_paths = list(Path(decoded).glob("smali*/org/op13/repairs/MxBindingOwnership*.smali")) + list(Path(decoded).glob("smali*/org/op13/repairs/MxCleanup*.smali"))
    if {path.name for path in actual_paths} != expected_names or len(actual_paths) != len(sources):
        raise RuntimeError("Owned helper class set changed")
    for source in sources:
        expected = source.read_text()
        actual = native.one([p for p in actual_paths if p.name == source.name], "installed ownership class").read_text()
        validate_class(native, expected, actual)


def validate_class(native, expected, actual):
    def declarations(text):
        return [re.sub(r"\s+", " ", line.strip()) for line in text.splitlines()
                if line.strip().startswith((".class ", ".super ", ".implements ", ".field "))]
    if sorted(declarations(actual)) != sorted(declarations(expected)):
        raise RuntimeError("Existing ownership helper class/field structure changed")
    if len(declarations(actual)) != len(set(declarations(actual))):
        raise RuntimeError("Duplicate helper declarations")
    if set(re.findall(r"(?m)^\.field[^\n]* (\S+)$", actual)) != set(re.findall(r"(?m)^\.field[^\n]* (\S+)$", expected)):
        raise RuntimeError("Existing ownership helper fields changed")
    def method_map(text):
        items = [m.group() for m in native.METHOD.finditer(text)]
        result = {signature(body): body for body in items}
        if len(items) != len(result):
            raise RuntimeError("Duplicate helper method signatures")
        return result
    expected_methods, actual_methods = method_map(expected), method_map(actual)
    if set(expected_methods) != set(actual_methods):
        raise RuntimeError("Existing ownership helper methods changed")
    for sig in expected_methods:
        if actual_methods[sig].splitlines()[0].split() != expected_methods[sig].splitlines()[0].split():
            raise RuntimeError("Existing ownership helper method flags changed")
        if normalized(native, actual_methods[sig]) != normalized(native, expected_methods[sig]):
            raise RuntimeError("Existing ownership helper behavior changed: " + sig)
        if (" synchronized " in actual_methods[sig].splitlines()[0]) != (" synchronized " in expected_methods[sig].splitlines()[0]):
            raise RuntimeError("Existing ownership helper synchronization changed")


def patch(session, report, port, payload=None):
    session, report = Path(session), Path(report)
    native = load_native(port)
    path, before, owner, pairs, cleanup = locate(native, session / "decoded")
    for pair in pairs:
        pair["owner_text"] = before
    existing = any(HBIND in p["bind"] or HUNBIND in p["unbind"] for p in pairs)
    if payload is None:
        payload = native.build_helpers(port, [HERE / "java/org/op13/repairs/MxBindingOwnership.java"], report / "helper-build")
    payload = Path(payload)
    if any(payload.glob("smali*/org/op13/repairs/MxCleanup*.smali")):
        # Supplied test payloads may be reused for different current owners;
        # never mutate a build's evidence payload to retarget a fixture.
        import shutil
        destination = report / "current-helper-payload"
        shutil.copytree(payload, destination)
        payload = destination
    helper_dir = native.one(payload.glob("smali*/org/op13/repairs"), "helper source root")
    for pair in pairs:
        (helper_dir / (runner_descriptor(pair).rsplit("/", 1)[1][:-1] + ".smali")).write_text(cleanup_runner(pair, owner))
    after = before
    for pair in pairs:
        if existing:
            if HBIND not in pair["bind"] or HUNBIND not in pair["unbind"] or BIND in pair["bind"] or UNBIND in pair["unbind"]:
                raise RuntimeError("Partial existing Mx ownership repair")
            if " synchronized " in pair["bind"].splitlines()[0] or " synchronized " in pair["unbind"].splitlines()[0]:
                raise RuntimeError("Existing Mx lifecycle holds a monitor across external calls")
            expected = make_unbind(native, pair, owner)
            if normalized(native, expected) != normalized(native, pair["unbind"]):
                raise RuntimeError("Existing Mx cleanup flow changed")
            bridge = native.one(native.methods(before, bridge_signature(pair, owner)), "existing cleanup continuation bridge").group()
            if bridge.splitlines()[0].split() != cleanup_bridge(pair, owner).splitlines()[0].split():
                raise RuntimeError("Existing Mx cleanup continuation flags changed")
            if normalized(native, bridge) != normalized(native, cleanup_bridge(pair, owner)):
                raise RuntimeError("Existing Mx cleanup continuation changed")
        else:
            validate_stock(native, pair, owner)
            updated_bind = pair["bind"].replace(", " + BIND, ", " + HBIND)
            updated_bind = re.sub(r"invoke-virtual(?= \{[^\n]+, " + re.escape(HBIND) + r")", "invoke-static", updated_bind)
            after = after.replace(pair["bind"], updated_bind, 1)
            after = after.replace(pair["unbind"], make_unbind(native, pair, owner), 1)
            if native.methods(before, bridge_signature(pair, owner)):
                raise RuntimeError("Cleanup bridge collision")
            after += "\n\n" + cleanup_bridge(pair, owner) + "\n"
    if " synchronized " in cleanup.splitlines()[0]:
        raise RuntimeError("Shared cleanup holds a monitor across external calls")
    if existing:
        validate_helper(native, session / "decoded", payload)
    else:
        # No writes until both independent original flows have passed validation.
        if any(Path(session / "decoded").glob("smali*/org/op13/repairs/MxBindingOwnership.smali")):
            raise RuntimeError("Unowned helper collision")
        native.record(session, path, before, after, report)
        native.install_helpers(session, path, payload, report)
        native.widen_strings(session, report)
    result = {"status": "already_patched" if existing else "patched", "owner": owner,
              "owner_path": path.relative_to(session / "decoded").as_posix(),
              "changed_entries": (session / "changed.entries").read_text().splitlines() if (session / "changed.entries").exists() else [],
              "registration": "attempt ownership retained before bind, including false/throw", "service_readiness": "independent",
              "reconnect": "existing disconnected callbacks unchanged", "device_validated": False}
    report.mkdir(parents=True, exist_ok=True)
    (report / "patch-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--port", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(patch(args.session, args.record, args.port)))
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
