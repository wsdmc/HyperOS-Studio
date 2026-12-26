#!/usr/bin/env python3
"""Plan default removals against current manifests; never mutate the project here."""
from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import stat
import struct
import subprocess
import sys
import zipfile

PACKAGE = "com.miui.daemon"
_PACKAGE_UTF8 = PACKAGE.encode("utf-8")
_PACKAGE_UTF16LE = PACKAGE.encode("utf-16-le")
_PKG_NAME_RE = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*")
PROPERTY = "persist.sys.qseelogd"
BINARY = "/system_ext/bin/qseelogd"
RC = "/system_ext/etc/init/init.qseelogd.rc"
PARTS = ("system", "system_ext", "product", "mi_ext", "mi_product")
# Explicit user-approved scope exception: preserve only these exact empty files.
# A future nonempty file at any of these paths must still pass manifest parsing.
OUT_OF_SCOPE_EMPTY_APKS = frozenset({
    "system/system/priv-app/SystemHelper/SystemHelper.apk",
    "mi_ext/system/priv-app/SystemHelper/SystemHelper.apk",
    "product/app/messaging/messaging.apk",
    "mi_ext/product/app/messaging/messaging.apk",
})


def safe_path(root: Path, path: Path, *, missing=True) -> Path:
    root = root.resolve()
    path = Path(os.path.abspath(path))
    try:
        rel = path.relative_to(root)
    except ValueError:
        raise ValueError(f"Path outside project: {path}") from None
    if not rel.parts or any(c.isspace() for c in rel.as_posix()) or "\\" in rel.as_posix():
        raise ValueError(f"Unsafe project path: {path}")
    cursor = root
    for part in rel.parts:
        cursor /= part
        if cursor.is_symlink() or (hasattr(cursor, "is_junction") and cursor.is_junction()):
            raise ValueError(f"Refuse symlink/junction path: {cursor}")
    if not missing and not path.exists():
        raise ValueError(f"Missing project path: {path}")
    return path


def words(line: str) -> list[str]:
    return shlex.split(line, comments=True, posix=True)


def replace_word(line: str, index: int, value: str) -> str:
    """Replace one parsed argument while retaining all other source text."""
    spans = []
    start = None
    quote = None
    cursor = 0
    while cursor < len(line):
        char = line[cursor]
        if quote is None and (char.isspace() or char == "#"):
            if start is not None:
                spans.append((start, cursor))
                start = None
            if char == "#":
                break
        else:
            if start is None:
                start = cursor
            if char == "\\" and quote != "'":
                cursor += 1
            elif char in {"'", '"'}:
                if quote is None:
                    quote = char
                elif quote == char:
                    quote = None
        cursor += 1
    if start is not None:
        spans.append((start, cursor))
    original = words(line)
    if quote is not None or len(spans) != len(original) or not 0 <= index < len(spans):
        raise ValueError("Ambiguous RC argument boundaries")
    begin, end = spans[index]
    revised = line[:begin] + value + line[end:]
    expected = original[:]
    expected[index] = value
    if words(revised) != expected:
        raise ValueError("RC argument replacement changed unrelated parameters")
    return revised


def collector_reference(token: str) -> bool:
    return token in {"qseelogd", BINARY, RC, "/cache/qseelog", PROPERTY} or token.startswith("property:" + PROPERTY + "=")


def rewrite_rc(text: str, dedicated=False) -> str | None:
    """Remove exact collector actions; reject uncertain executable/import syntax."""
    lines = text.splitlines(keepends=True)
    chunks: list[tuple[list[str], list[str]]] = []
    prefix: list[str] = []
    header: list[str] | None = None
    body: list[str] = []
    for line in lines:
        tokens = words(line)
        if tokens and tokens[0] in {"on", "service", "import"}:
            if header is not None:
                chunks.append((header, body))
            elif prefix:
                chunks.append(([], prefix))
            header, body, prefix = [line], [], []
        elif header is None:
            prefix.append(line)
        else:
            body.append(line)
    if header is not None:
        chunks.append((header, body))
    elif prefix:
        chunks.append(([], prefix))
    output = []
    changed = False
    for head, content in chunks:
        tokens = words(head[0]) if head else []
        if tokens[:2] == ["service", "qseelogd"]:
            if len(tokens) < 3 or tokens[2] != BINARY:
                raise ValueError("qseelogd service executable is unknown")
            for line in content:
                option = words(line)
                if option and option[0] not in {"class", "user", "group", "oneshot", "disabled", "seclabel"}:
                    raise ValueError("Unknown collector service option/action: " + line.strip())
            changed = True
            continue
        if tokens and tokens[0] == "import" and len(tokens) == 2 and tokens[1] == RC:
            if any(words(x) for x in content):
                raise ValueError("Unexpected commands following collector import")
            changed = True
            output.extend(x for x in content if not words(x))
            continue
        kept = []
        for line in content:
            cmd = words(line)
            if len(cmd) == 2 and cmd[0] in {"start", "stop", "restart", "enable"} and cmd[1] == "qseelogd":
                changed = True
                continue
            if len(cmd) >= 2 and cmd[:2] == ["mkdir", "/cache/qseelog"]:
                changed = True
                continue
            if len(cmd) == 3 and cmd[:2] == ["setprop", PROPERTY]:
                if cmd[2] not in {"true", "false"}:
                    raise ValueError("Unknown qseelogd property value")
                if cmd[2] == "true":
                    line = replace_word(line, 2, "false")
                    changed = True
            elif cmd and any(collector_reference(x) for x in cmd):
                raise ValueError("Unknown collector command: " + line.strip())
            kept.append(line)
        if tokens and any(collector_reference(x) for x in tokens):
            if not (tokens[0] == "on" and len(tokens) == 2 and tokens[1] in {
                "property:" + PROPERTY + "=true", "property:" + PROPERTY + "=false"
            }):
                raise ValueError("Unknown collector section: " + head[0].strip())
            if any(words(x) for x in kept):
                raise ValueError("Collector trigger also controls unrelated commands")
        if tokens and tokens[0] == "on" and not any(words(x) for x in kept):
            # Leave pre-existing empty sections alone; remove emptied target actions.
            if any(words(x) for x in content):
                continue
        output.extend(head + kept)
    rendered = "".join(output)
    if dedicated:
        if any(words(x) for x in rendered.splitlines()):
            raise ValueError("Dedicated collector RC contains unrelated content")
        return None
    if changed and not any(words(x) for x in rendered.splitlines()):
        return None
    return rendered


def rewrite_prop(text: str) -> str:
    result = []
    seen = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and stripped.split("=", 1)[0].strip() == PROPERTY:
            if seen or "=" not in stripped:
                raise ValueError("Duplicate or invalid qseelogd property")
            seen = True
            if stripped.split("=", 1)[1].strip() not in {"true", "false"}:
                raise ValueError("Unknown qseelogd property value")
            line = line[:len(line) - len(line.lstrip())] + PROPERTY + "=false" + ("\n" if line.endswith("\n") else "")
        result.append(line)
    return "".join(result)


def fast_manifest_package(path: Path) -> str | None:
    """Extract manifest package directly from binary AXML; return None to defer to aapt2.

    Any APK whose raw AndroidManifest.xml bytes contain the target package name
    (UTF-8 or UTF-16LE), or whose binary AXML cannot be strictly decoded, returns
    None so authoritative aapt2 dump xmltree handles it.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            data = archive.read("AndroidManifest.xml")
    except (OSError, KeyError, zipfile.BadZipFile, zipfile.LargeZipFile, ValueError):
        return None
    if _PACKAGE_UTF8 in data or _PACKAGE_UTF16LE in data:
        return None
    if len(data) < 8:
        return None
    root_type, root_header, total_size = struct.unpack_from("<HHI", data, 0)
    if root_type != 0x0003 or root_header != 8 or total_size < 8 or total_size > len(data):
        return None

    pool_info = None
    string_cache: dict[int, str] = {}

    def get_string(idx: int) -> str:
        cached = string_cache.get(idx)
        if cached is not None:
            return cached
        string_count, is_utf8, indexes_base, strings_base, strings_end = pool_info
        if idx >= string_count:
            raise ValueError("string index out of range")
        rel_off = struct.unpack_from("<I", data, indexes_base + 4 * idx)[0]
        pos = strings_base + rel_off
        if pos >= strings_end:
            raise ValueError("string offset out of range")
        if is_utf8:
            u = data[pos]
            pos += 1
            if u & 0x80:
                pos += 1
            if pos >= strings_end:
                raise ValueError("truncated utf8 length")
            n = data[pos]
            pos += 1
            if n & 0x80:
                if pos >= strings_end:
                    raise ValueError("truncated utf8 ext length")
                n = ((n & 0x7F) << 8) | data[pos]
                pos += 1
            end = pos + n
            if end >= strings_end or data[end] != 0:
                raise ValueError("unterminated utf8 string")
            text = data[pos:end].decode("utf-8")
        else:
            if pos + 2 > strings_end:
                raise ValueError("truncated utf16 length")
            u = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            if u & 0x8000:
                if pos + 2 > strings_end:
                    raise ValueError("truncated utf16 ext length")
                u = ((u & 0x7FFF) << 16) | struct.unpack_from("<H", data, pos)[0]
                pos += 2
            end = pos + u * 2
            if end + 2 > strings_end or data[end : end + 2] != b"\x00\x00":
                raise ValueError("unterminated utf16 string")
            text = data[pos:end].decode("utf-16-le")
        string_cache[idx] = text
        return text

    manifest_count = 0
    names: list[str] = []
    offset = root_header
    try:
        while offset + 8 <= total_size:
            ctype, chead, csize = struct.unpack_from("<HHI", data, offset)
            if chead < 8 or csize < chead or offset + csize > total_size:
                return None
            if ctype == 0x0001:
                if pool_info is not None or chead < 28:
                    return None
                string_count, _style_count, flags, strings_start, styles_start = struct.unpack_from(
                    "<IIIII", data, offset + 8
                )
                indexes_base = offset + chead
                strings_base = offset + strings_start
                strings_end = offset + (styles_start if styles_start else csize)
                if indexes_base + 4 * string_count > strings_base or not (
                    strings_base <= strings_end <= offset + csize
                ):
                    return None
                pool_info = (string_count, bool(flags & 0x100), indexes_base, strings_base, strings_end)
            elif ctype == 0x0102:
                if pool_info is None or offset + chead + 20 > offset + csize:
                    return None
                _ns, name_idx, attr_start, attr_size, attr_count = struct.unpack_from(
                    "<IIHHH", data, offset + chead
                )
                if get_string(name_idx) == "manifest":
                    manifest_count += 1
                    attr_base = offset + chead + attr_start
                    if attr_size < 20 or attr_base + attr_size * attr_count > offset + csize:
                        return None
                    for i in range(attr_count):
                        at = attr_base + i * attr_size
                        attr_ns, attr_name, raw_val, _val_size, _res0, val_type, val_data = struct.unpack_from(
                            "<IIIHBBI", data, at
                        )
                        if attr_ns == 0xFFFFFFFF and get_string(attr_name) == "package":
                            if val_type == 0x03:
                                names.append(get_string(val_data))
                            elif raw_val != 0xFFFFFFFF:
                                names.append(get_string(raw_val))
                            else:
                                return None
            offset += csize
    except (ValueError, UnicodeDecodeError, struct.error, IndexError):
        return None
    if manifest_count != 1 or len(names) != 1 or not _PKG_NAME_RE.fullmatch(names[0]):
        return None
    if names[0] == PACKAGE:
        return None
    return names[0]


def package_name(aapt2: Path, path: Path) -> str:
    command = [str(aapt2), "dump", "xmltree", str(path), "--file", "AndroidManifest.xml"]
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise ValueError(f"aapt2 manifest failed ({proc.returncode}): {path}: {proc.stderr.strip()[:400]}")
    # Read package on the manifest root, never a nested metadata string.
    manifest_indent = None
    names = []
    manifest_count = 0
    for line in proc.stdout.splitlines():
        node = re.match(r"(\s*)E: (\S+)", line)
        if node:
            if node[2] == "manifest":
                manifest_count += 1
                manifest_indent = len(node[1])
            elif manifest_indent is not None:
                manifest_indent = None
        if manifest_indent is not None:
            found = re.match(r'\s*A: package="([^"\n]+)"', line)
            if found:
                names.append(found[1])
    if manifest_count != 1 or len(names) != 1 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*", names[0]):
        raise ValueError(f"Unknown/ambiguous manifest package: {path}")
    return names[0]


LOG_RC_TARGET = "system/system/etc/init/bt_trash_log_disable.rc"
LOG_RC_TRIGGERS = (
    "post-fs-data", "boot", "property:sys.boot_completed=1", "property:dev.bootcomplete=1",
    "property:init.svc.vendor.bluetooth-aidl-qti=running",
    "property:init.svc.vendor.bluetooth-aidl-qti=restarting",
    "property:persist.vendor.bluetooth.state=1",
)
SNOOP_PROPERTIES = {"persist.bluetooth.btsnooplogmode": "disabled",
                    "persist.bluetooth.btsnoopenable": "false"}


def read_log_tags(source: Path) -> dict[str, str]:
    props = {}
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"((?:persist\.)?log\.tag(?:\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)?)=S", line)
        if not match or match[1] in props:
            raise ValueError(f"Invalid/duplicate SILENT log tag at {source}:{number}")
        props[match[1]] = "S"
    if any(key in props for key in ("log.tag", "persist.log.tag")) and not all(
        key in props for key in ("log.tag", "persist.log.tag")
    ):
        raise ValueError("Global SILENT requires both log.tag and persist.log.tag")
    return props


def stage_text(path: Path, target: Path, content: str, *, new=False) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    os.chmod(path, 0o644 if new else stat.S_IMODE(target.stat().st_mode))
    if hasattr(os, "chown"):
        owner = (0, 0) if new else (target.stat().st_uid, target.stat().st_gid)
        os.chown(path, *owner)


def plan_log_tags(project: Path, work: Path, source: Path, port: Path) -> dict:
    """Stage explicit SILENT properties, using the existing build.prop merger."""
    report = {"source": str(source), "target": "system/system/build.prop",
              "status": "skipped", "warnings": [], "prior_values": {},
              "other_assignments": [], "changed": False, "device_tested": False,
              "operations": []}
    target = safe_path(project, project / report["target"])
    safe_path(source.parent, source)
    if not source.exists():
        report["warnings"].append("Missing log tag list; skip: " + str(source))
        return report
    if not source.is_file() or source.stat().st_nlink != 1:
        raise ValueError("Log tag list must be an independent regular file")
    props = read_log_tags(source)
    if not props:
        report["warnings"].append("Empty log tag list; skip")
        return report
    report["count"] = len(props)
    global_silent = props.get("log.tag") == props.get("persist.log.tag") == "S"
    report["global_silent"] = global_silent
    report["removed_redundant_overrides"] = []
    # Both lookup forms must agree: a direct tag masks its persistent counterpart.
    watched = {key: "S" for key in props}
    for key in props:
        tagkey = key.removeprefix("persist.")
        watched[tagkey] = "S"
        watched["persist." + tagkey] = "S"
    updates = {}
    for part in ("system", "system_ext", "product", "vendor", "odm"):
        root = safe_path(project, project / part)
        if not root.exists():
            continue
        for folder, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not (Path(folder) / d).is_symlink())
            for name in sorted(names):
                path = Path(folder) / name
                if path.suffix not in {".prop", ".rc", ".sh"} or path == project / LOG_RC_TARGET:
                    continue
                if path.is_symlink():
                    report["warnings"].append("Uninspected configuration alias: " + str(path.relative_to(project)))
                    continue
                safe_path(project, path, missing=False)
                content = path.read_bytes()
                if content.startswith(b"!<symlink>"):
                    report["warnings"].append("Uninspected configuration link marker: " + str(path.relative_to(project)))
                    continue
                lines = content.decode("utf-8").splitlines(keepends=True)
                revised = []
                seen = set()
                for number, line in enumerate(lines, 1):
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#"):
                        revised.append(line)
                        continue
                    key = None
                    if path.suffix == ".prop":
                        candidate, separator, value = stripped.partition("=")
                        candidate, value = candidate.strip(), value.strip()
                        if candidate in watched or (global_silent and re.fullmatch(r"(?:persist\.)?log\.tag(?:\.[^\s=]+)?", candidate)):
                            key = candidate
                            if not separator or key in seen:
                                raise ValueError(f"Invalid/duplicate selected property: {path}:{number}")
                            seen.add(key)
                    else:
                        # Only exact literal setprop assignments are rewritten.
                        # Comments, property triggers and other program logic stay intact.
                        # Gate shell parsing on a literal command and property name.
                        # Unrelated RC/shell lines can contain legal continuations or
                        # multiline quotes that are not independently shlex-parseable.
                        prefix = re.match(r'^\s*(?:setprop|/system/bin/setprop)\s+(\S+)', line)
                        candidate = prefix[1].strip("\"'") if prefix else None
                        selected_assignment = candidate in watched or (
                            global_silent and candidate is not None and
                            re.fullmatch(r"(?:persist\.)?log\.tag(?:\.[^\s=]+)?", candidate)
                        )
                        if selected_assignment:
                            tokens = words(line)
                            if len(tokens) != 3 or tokens[1] != candidate:
                                raise ValueError(f"Unknown selected log tag assignment: {path}:{number}")
                            _, key, value = tokens
                    if key is not None:
                        if value.upper() not in {"V", "D", "I", "W", "E", "F", "A", "S", "VERBOSE", "DEBUG", "INFO", "WARN", "WARNING", "ERROR", "FATAL", "ASSERT", "SILENT", "SUPPRESS"}:
                            raise ValueError(f"Nonliteral/unknown log level: {path}:{number}: {key}={value}")
                        if path == target and key in props:
                            report["prior_values"][key] = value
                        else:
                            report["other_assignments"].append({"path": path.relative_to(project).as_posix(),
                                "line": number, "key": key, "value": value, "replacement": "S"})
                        if global_silent and path.suffix == ".prop" and key not in props:
                            report["removed_redundant_overrides"].append({
                                "path": path.relative_to(project).as_posix(), "line": number,
                                "key": key, "prior_value": value})
                            continue
                        if value != "S":
                            if path.suffix == ".prop":
                                line = line[:len(line) - len(line.lstrip())] + key + "=S" + ("\n" if line.endswith("\n") else "")
                            else:
                                line = replace_word(line, 2, "S")
                    revised.append(line)
                text = "".join(revised)
                if text != "".join(lines):
                    if path.stat().st_nlink != 1 or not path.is_file():
                        raise ValueError("Selected config must be an independent regular file: " + str(path))
                    updates[path] = text
    if target.exists():
        if not target.is_file() or target.stat().st_nlink != 1:
            raise ValueError("Log tag target must be an independent regular file")
        staged = work / "log-tags-build.prop"
        stage_text(staged, target, updates.get(target, target.read_text(encoding="utf-8")))
        _sh = (lambda p: p.as_posix()) if os.name == "nt" else str
        command = ["bash", "-c", 'source "$1/tools/tools.sh" && merge_prop_file "$2" "$3"',
                   "log-tags", _sh(port), _sh(source), _sh(staged)]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise ValueError("Existing property merger failed: " + result.stdout + result.stderr)
        report["command"] = command
        report["staged"] = str(staged)
        updates[target] = staged.read_text(encoding="utf-8")
    else:
        report["warnings"].append("Missing build.prop; skip merge, retain boot RC delivery: " + str(target))
    for key in props:
        report["prior_values"].setdefault(key, None)
    for index, (path, text) in enumerate(sorted(updates.items())):
        original = path.read_text(encoding="utf-8")
        if text == original:
            continue
        staged = work / f"log-tags-config-{index:04d}"
        stage_text(staged, path, text)
        relative = path.relative_to(project).as_posix()
        patch = "".join(difflib.unified_diff(original.splitlines(keepends=True), text.splitlines(keepends=True),
                                             fromfile=relative, tofile=relative, n=0))
        report["operations"].append({"action": "replace", "path": relative, "source": str(staged), "patch": patch})
        if path == target:
            report["staged"] = str(staged)
            report["patch"] = patch
    report.update(status="prepared", changed=bool(report["operations"]))
    return report


def plan_log_rc(project: Path, work: Path, source: Path, tags: Path, metadata: dict, tool) -> dict:
    """Preflight the logging-only RC and stage file plus existing-tool metadata merges."""
    report = {"source": str(source), "target": LOG_RC_TARGET, "status": "skipped",
              "warnings": [], "operations": [], "device_tested": False}
    for path in (source, tags):
        safe_path(path.parent, path)
        if not path.exists():
            report["warnings"].append("Missing log RC/list; skip RC substep: " + str(path))
            return report
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Log RC/list must be an independent regular file: " + str(path))
    props = read_log_tags(tags)
    global_silent = props.get("log.tag") == props.get("persist.log.tag") == "S"
    if not props:
        report["warnings"].append("Empty tag list; skip RC substep")
        return report
    actions = {}
    current = None
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        tokens = words(line)
        if not tokens:
            continue
        if tokens[0] == "on":
            if len(tokens) != 2 or tokens[1] not in LOG_RC_TRIGGERS or tokens[1] in actions:
                raise ValueError(f"Unknown/duplicate log RC trigger: {source}:{number}")
            current = tokens[1]
            actions[current] = {}
        elif current is not None and len(tokens) == 3 and tokens[0] == "setprop":
            _, key, value = tokens
            allowed = props if global_silent or current == "property:sys.boot_completed=1" else {"log.tag.bluetooth": "S", "persist.log.tag.bluetooth": "S"}
            if key in actions[current] or {**allowed, **SNOOP_PROPERTIES}.get(key) != value:
                raise ValueError(f"Unknown/duplicate/non-logging log RC command: {source}:{number}")
            actions[current][key] = value
        else:
            raise ValueError(f"Unexpected log RC command: {source}:{number}")
    if set(actions) != set(LOG_RC_TRIGGERS):
        raise ValueError("Log RC does not retain the OS3 trigger set")
    for trigger, actual in actions.items():
        expected = props if global_silent or trigger == "property:sys.boot_completed=1" else {"log.tag.bluetooth": "S", "persist.log.tag.bluetooth": "S"}
        if actual != {**expected, **SNOOP_PROPERTIES}:
            raise ValueError("Log RC and selected properties differ at " + trigger)
    target = safe_path(project, project / LOG_RC_TARGET)
    if not (project / "system/system").is_dir():
        report["warnings"].append("Missing inner system tree; skip RC substep")
        return report
    if target.exists() and (not target.is_file() or target.stat().st_nlink != 1):
        raise ValueError("Log RC destination must be an independent regular file")
    pair = metadata.get("system")
    if not pair:
        raise ValueError("Missing system metadata for generated logging RC")
    metadata_patches = {"contexts": [], "fsconfig": []}
    for directory in (project / "system/system/etc", target.parent):
        safe_path(project, directory)
        if directory.exists():
            if not directory.is_dir():
                raise ValueError("Log RC parent is not a directory")
            continue
        rel = directory.relative_to(project).as_posix()
        metadata_patches["contexts"].append("/" + rel + " u:object_r:system_file:s0")
        metadata_patches["fsconfig"].append(rel + " 0 0 0755")
    metadata_patches["contexts"].append("/" + LOG_RC_TARGET.replace(".", r"\.") + " u:object_r:system_file:s0")
    metadata_patches["fsconfig"].append(LOG_RC_TARGET + " 0 0 0644")
    # Preflight merges use current helpers. Actual merge operations are emitted
    # after collector removals so they cannot reintroduce removed metadata.
    for kind, meta in zip(("contexts", "fsconfig"), pair):
        meta = safe_path(project, Path(meta), missing=False)
        if not meta.is_file() or meta.stat().st_nlink != 1:
            raise ValueError("Log RC metadata must be an independent regular file")
        patch = metadata_patches[kind]
        tool.normalize_lines_for_write(meta, tool.merge_metadata(patch, tool.read_lines(meta), kind), kind)
        staged = work / ("log-rc-" + kind)
        staged.write_text("\n".join(patch) + "\n", encoding="utf-8", newline="\n")
        report["operations"].append({"action": "merge-" + kind, "path": meta.relative_to(project).as_posix(), "source": str(staged)})
    content = source.read_text(encoding="utf-8")
    if not target.exists() or target.read_text(encoding="utf-8") != content:
        staged = work / "bt_trash_log_disable.rc"
        stage_text(staged, target, content, new=True)
        report["operations"].append({"action": "replace", "path": LOG_RC_TARGET, "source": str(staged), "patch": "generated logging-only RC"})
    report.update(status="prepared", property_count=len(props), triggers=list(actions), changed=len(report["operations"]) > 2)
    return report


def scan_roots(project: Path):
    mappings = [("system", "system"), ("system_ext", ""), ("product", ""),
                ("mi_ext", "system"), ("mi_ext", "system_ext"), ("mi_ext", "product"),
                ("mi_product", "product"), ("mi_ext", "etc"), ("mi_product", "etc"),
                ("system", "mi_ext/etc")]
    for part, inner in mappings:
        root = safe_path(project, project / part / inner)
        if root.exists():
            if not root.is_dir():
                raise ValueError(f"Partition root is not a directory: {root}")
            yield part, root


def load_metadata_tool(path: Path):
    spec = importlib.util.spec_from_file_location("port_partition_metadata", path)
    if not spec or not spec.loader:
        raise ValueError("Cannot load existing port metadata tool")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_plan(project: Path, aapt2: Path, metadata: dict, work: Path, metadata_tool=None, *, manifest_only=False) -> dict:
    project = project.resolve()
    roots = list(scan_roots(project))
    report = {"project": str(project), "aapt2": str(aapt2), "manifest_command": "aapt2 dump xmltree APK --file AndroidManifest.xml",
              "packages": [], "operations": [], "warnings": [], "out_of_scope": [],
              "excluded": ["/data", "vendor", "odm", "original DLKM"]}
    files = []
    for part, root in roots:
        for folder, dirs, names in os.walk(root, followlinks=False):
            linked = [d for d in dirs if (Path(folder) / d).is_symlink() or (hasattr(Path, "is_junction") and (Path(folder) / d).is_junction())]
            for d in linked:
                if (Path(folder) / d).relative_to(root).parts[0] in {"app", "priv-app"}:
                    raise ValueError("Cannot prove APK coverage through directory alias: " + str(Path(folder) / d))
                report["warnings"].append("Skipped directory alias: " + str(Path(folder) / d))
                dirs.remove(d)
            for name in sorted(names):
                path = Path(folder) / name
                if name.lower().endswith((".apk", ".rc", ".prop")) or name.endswith("file_contexts"):
                    if path.is_symlink() and path.suffix.lower() != ".apk" and name != "init.qseelogd.rc":
                        report["warnings"].append("Skipped non-APK file alias: " + str(path))
                        continue
                    files.append((part, root, safe_path(project, path, missing=False)))
    apks = {}
    preserved_empty_apks = set()
    errors = []
    work.mkdir(parents=True, exist_ok=True)
    apk_paths: list[Path] = []
    for part, root, path in files:
        if path.suffix.lower() == ".apk":
            relative = path.relative_to(project).as_posix()
            if relative in OUT_OF_SCOPE_EMPTY_APKS and path.is_file() and path.stat().st_size == 0:
                report["out_of_scope"].append({"path": relative, "size": 0, "status": "out_of_scope",
                                               "reason": "explicit user-approved exact-path empty APK exception; preserve file"})
                preserved_empty_apks.add(path)
                report["warnings"].append("out_of_scope: preserve user-excluded zero-byte APK: " + relative)
                continue
            apk_paths.append(path)
    fast_results: dict[Path, str] = {}
    need_aapt2: list[Path] = []
    if len(apk_paths) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(apk_paths))) as pool:
            for path, pkg in zip(apk_paths, pool.map(fast_manifest_package, apk_paths)):
                if pkg is not None:
                    fast_results[path] = pkg
                else:
                    need_aapt2.append(path)
    else:
        for path in apk_paths:
            pkg = fast_manifest_package(path)
            if pkg is not None:
                fast_results[path] = pkg
            else:
                need_aapt2.append(path)
    aapt2_results: dict[Path, tuple[str | None, str | None]] = {}
    if need_aapt2:
        def _probe(apk_path: Path) -> tuple[Path, str | None, str | None]:
            try:
                return apk_path, package_name(aapt2, apk_path), None
            except ValueError as exc:
                return apk_path, None, str(exc)

        if len(need_aapt2) == 1:
            p, pkg, err = _probe(need_aapt2[0])
            aapt2_results[p] = (pkg, err)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(need_aapt2))) as pool:
                for p, pkg, err in pool.map(_probe, need_aapt2):
                    aapt2_results[p] = (pkg, err)
    for path in apk_paths:
        relative = path.relative_to(project).as_posix()
        if path in fast_results:
            pkg = fast_results[path]
            apks[path] = pkg
            report["packages"].append({"path": relative, "package": pkg})
        else:
            pkg, err = aapt2_results[path]
            if err is None and pkg is not None:
                apks[path] = pkg
                report["packages"].append({"path": relative, "package": pkg})
            else:
                errors.append({"path": relative, "error": err or "Unknown manifest error", "size": path.stat().st_size})
    inventory = {"project": str(project), "parsed": report["packages"], "errors": errors, "out_of_scope": report["out_of_scope"],
                 "target_matches": [p for p in report["packages"] if p["package"] == PACKAGE]}
    (work / "manifest-inventory.json").write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if errors:
        raise ValueError(f"{len(errors)} APK manifests could not be read; see {work / 'manifest-inventory.json'}; first: {errors[0]['error']}")
    if manifest_only:
        return report
    removals: dict[Path, str] = {}
    for apk, pkg in apks.items():
        if pkg != PACKAGE:
            continue
        part, root, _ = next(row for row in files if row[2] == apk)
        rel = apk.relative_to(root)
        if rel.parts[0] not in {"app", "priv-app"}:
            raise ValueError(f"Target package has unsupported install layout: {apk}")
        candidate = root / rel.parts[0] / rel.parts[1] if len(rel.parts) >= 3 else apk
        if candidate.is_dir() and (any(name != PACKAGE for p, name in apks.items() if p.is_relative_to(candidate))
                                   or any(p.is_relative_to(candidate) for p in preserved_empty_apks)):
            # Preserve the other package and all shared assets. Remove only the
            # proven target APK and its basename-specific compiled companions.
            removals[apk] = part
            if any(p != apk and p.parent == apk.parent and p.stem == apk.stem for p in apks):
                raise ValueError(f"Ambiguous compiled companion ownership: {apk}")
            companions = [apk.with_name(apk.name + suffix) for suffix in (".fsv_meta", ".prof", ".bprof")]
            oat = safe_path(project, apk.parent / "oat")
            if oat.exists():
                if not oat.is_dir():
                    raise ValueError(f"oat is not a directory: {oat}")
                for isa in oat.iterdir():
                    safe_path(project, isa, missing=False)
                    if not isa.is_dir():
                        raise ValueError(f"Unexpected compiled companion layout: {isa}")
                    companions.extend(isa / (apk.stem + suffix) for suffix in (".odex", ".vdex", ".art"))
            for companion in companions:
                safe_path(project, companion)
                if companion.exists():
                    if not companion.is_file():
                        raise ValueError(f"Compiled companion is not a file: {companion}")
                    removals[companion] = part
        else:
            removals[candidate] = part
    if not removals:
        report["warnings"].append("com.miui.daemon absent from scanned current manifests; skip")
    updates: dict[Path, str] = {}
    for part, root, path in files:
        if any(path.is_relative_to(p) for p in removals):
            continue
        if path.suffix not in {".rc", ".prop"}:
            continue
        original = path.read_text(encoding="utf-8")
        dedicated = path.relative_to(root).as_posix() == "etc/init/init.qseelogd.rc" and root.name == "system_ext"
        if not dedicated and "qseelogd" not in original and "/cache/qseelog" not in original:
            continue
        if path.suffix == ".rc":
            revised = rewrite_rc(original, dedicated=dedicated)
            if revised is None:
                removals[path] = part
            elif revised != original:
                updates[path] = revised
        else:
            revised = rewrite_prop(original)
            if revised != original:
                updates[path] = revised
    # Explicit paths are queued even if absent so stale metadata is removed.
    for part, root in roots:
        if root.name == "system_ext":
            for rel in ("bin/qseelogd", "etc/init/init.qseelogd.rc"):
                path = safe_path(project, root / rel)
                if path.exists() and not path.is_file():
                    raise ValueError(f"Collector target is not a regular file: {path}")
                removals[path] = part
    for path, part in sorted(removals.items()):
        rel = path.relative_to(project / part).as_posix()
        pair = metadata.get(part)
        if not pair or not all(Path(p).exists() for p in pair):
            if path.exists():
                raise ValueError(f"Missing contexts/fsconfig for deletion: {part}/{rel}")
            report["warnings"].append("Missing metadata for absent target; skip: " + part + "/" + rel)
            continue
        for meta_path in pair:
            safe_path(project, Path(meta_path), missing=False)
        if metadata_tool:
            for kind, meta_path in zip(("contexts", "fsconfig"), pair):
                prefix = ("/" if kind == "contexts" else "") + part + "/" + rel
                revised = metadata_tool.remove_prefix(metadata_tool.read_lines(Path(meta_path)), kind, prefix)
                metadata_tool.normalize_lines_for_write(Path(meta_path), revised, kind)
        report["operations"].append({"action": "remove", "part": part, "relative": rel, "present": path.exists()})
    # Runtime labels describe final partition paths. A deletion in an extra
    # source (mi_ext/mi_product) is not proof that its projected final path is
    # deleted: a different package may survive there after the merge.
    final_roots = {"system": project / "system/system",
                   "system_ext": project / "system_ext", "product": project / "product"}
    runtime_prefixes = []
    for operation in report["operations"]:
        final_root = final_roots.get(operation["part"])
        if final_root is None:
            continue
        target = project / operation["part"] / operation["relative"]
        if target.is_relative_to(final_root):
            runtime_prefixes.append("/" + operation["part"] + "/" + target.relative_to(final_root).as_posix())
    # Source tables are not final outputs and retain their own labels. Their
    # external packing metadata was cleaned by the source deletion above.
    if metadata_tool:
        for part, root, path in files:
            if (not path.name.endswith("file_contexts") or part not in final_roots
                    or not path.is_relative_to(final_roots[part])):
                continue
            original = metadata_tool.read_lines(path)
            revised = original
            for prefix in runtime_prefixes:
                # Only invoke removal when the runtime table actually has that path.
                if any(metadata_tool.prefix_matches(metadata_tool.metadata_key(line, "contexts") or "", prefix, regex_boundaries=True) for line in revised):
                    revised = metadata_tool.remove_prefix(revised, "contexts", prefix)
            if revised != original:
                updates[path] = "\n".join(revised) + "\n"
    stage = work / "staged"
    stage.mkdir(parents=True, exist_ok=True)
    for n, (path, content) in enumerate(sorted(updates.items())):
        target = stage / f"{n:04d}.txt"
        target.write_text(content, encoding="utf-8", newline="\n")
        os.chmod(target, stat.S_IMODE(path.stat().st_mode))
        if hasattr(os, "chown"):
            os.chown(target, path.stat().st_uid, path.stat().st_gid)
        relative = path.relative_to(project).as_posix()
        patch = "".join(difflib.unified_diff(path.read_text(encoding="utf-8").splitlines(keepends=True),
                        content.splitlines(keepends=True), fromfile=relative, tofile=relative, n=0))
        report["operations"].append({"action": "replace", "path": relative, "source": str(target), "patch": patch})
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--aapt2", type=Path)
    parser.add_argument("--apktool-jar", type=Path)
    parser.add_argument("--metadata-tool", type=Path, required=True)
    parser.add_argument("--manifest-only", action="store_true", help="Read-only manifest inventory; never plan mutations")
    parser.add_argument("--log-tags", type=Path, help="Selected device log thresholds, merged through existing tools")
    parser.add_argument("--port", type=Path, help="Existing framework for property merge")
    parser.add_argument("--log-rc", type=Path, help="Logging-only OS3-derived init RC")
    parser.add_argument("--metadata", nargs=3, action="append", default=[], metavar=("PART", "CONTEXTS", "FSCONFIG"))
    args = parser.parse_args()
    try:
        args.work.mkdir(parents=True, exist_ok=True)
        aapt = args.aapt2
        if aapt is None:
            if args.apktool_jar is None:
                raise ValueError("Provide existing aapt2 or resolved APKTool JAR")
            member = "prebuilt/windows/aapt2.exe" if os.name == "nt" else "prebuilt/linux/aapt2"
            aapt = args.work / Path(member).name
            with zipfile.ZipFile(args.apktool_jar) as archive:
                aapt.write_bytes(archive.read(member))
            aapt.chmod(0o755)
        tool = load_metadata_tool(args.metadata_tool)
        tags = None
        if args.log_tags and not args.manifest_only:
            if not args.port:
                raise ValueError("--log-tags requires --port")
            tags = plan_log_tags(args.project.resolve(), args.work, args.log_tags, args.port)
        report = build_plan(args.project, aapt, {p: (c, f) for p, c, f in args.metadata}, args.work, tool, manifest_only=args.manifest_only)
        if tags:
            report["log_tags"] = tags
            report["warnings"].extend(tags["warnings"])
            for op in tags["operations"]:
                existing = next((old for old in report["operations"] if old.get("path") == op["path"]), None)
                staged = Path(op["source"])
                # A shared RC/prop can also contain collector cleanup; compose
                # both changes on the staged current file before publication.
                content = staged.read_text(encoding="utf-8")
                if op["path"].endswith(".prop"):
                    content = rewrite_prop(content)
                elif op["path"].endswith(".rc") and "qseelogd" in content:
                    content = rewrite_rc(content)
                    if content is None:
                        raise ValueError("Selected logging RC unexpectedly removed by collector cleanup")
                staged.write_text(content, encoding="utf-8", newline="\n")
                if existing:
                    existing.update(op)
                else:
                    report["operations"].append(op)
        if args.log_rc and args.log_tags and not args.manifest_only:
            rc = plan_log_rc(args.project.resolve(), args.work, args.log_rc, args.log_tags,
                             {p: (c, f) for p, c, f in args.metadata}, tool)
            report["log_rc"] = rc
            report["warnings"].extend(rc["warnings"])
            report["operations"].extend(rc["operations"])
        (args.work / "plan.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with (args.work / "operations.tsv").open("w", encoding="utf-8", newline="\n") as stream:
            _sh = (lambda x: Path(x).as_posix()) if os.name == "nt" else str
            for op in report["operations"]:
                values = ("remove", op["part"], op["relative"]) if op["action"] == "remove" else (op["action"], op["path"], _sh(op["source"]))
                stream.write("\t".join(values) + "\n")
        print(f"Manifest scan: {len(report['packages'])} APK; planned operations: {len(report['operations'])}")
        for message in report["warnings"]:
            print("WARN: " + message, file=sys.stderr)
        return 0
    except (ValueError, OSError, zipfile.BadZipFile, KeyError, RuntimeError) as exc:
        print("defaults: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
