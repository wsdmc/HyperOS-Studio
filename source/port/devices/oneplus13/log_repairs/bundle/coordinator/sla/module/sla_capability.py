#!/usr/bin/env python3
"""Reduce identical SLA lookup stacks; retain every actual acquisition/fault."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import difflib
import json
from pathlib import Path
import re
import sys
import sla_logging

CLASS = "Lcom/xiaomi/NetworkBoost/slaservice/SlaHalClient;"
HIDL = "Lvendor/qti/sla/service/V1_0/ISlaService;"
CALL = f"invoke-static {{}}, {HIDL}->getService(){HIDL}"
METHOD_RE = re.compile(r"(?ms)^\.method[^\n]*\n.*?^\.end method[^\n]*(?:\n|$)")
LABEL_RE = re.compile(r"(?<![\w/;])(:[A-Za-z_][\w]*)")
DEX_RE = re.compile(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex")
DEBUG = (".line ", ".local ", ".end local ", ".restart local ", ".param ",
         ".end param", ".prologue", ".epilogue")


def clean(line):
    # Comments and whitespace outside string literals are formatting, not code.
    chunks = re.split(r'("(?:[^"\\]|\\.)*")', line)
    for index in range(0, len(chunks), 2):
        if "#" in chunks[index]:
            chunks[index] = chunks[index].split("#", 1)[0]
            chunks = chunks[:index + 1]
            break
    for index in range(0, len(chunks), 2):
        chunks[index] = re.sub(r"\s+", " ", chunks[index])
        chunks[index] = re.sub(r"\s*,\s*", ", ", chunks[index])
        chunks[index] = re.sub(r"\{\s*", "{", chunks[index])
        chunks[index] = re.sub(r"\s*\}", "}", chunks[index])
    line = "".join(chunks).strip()
    line = re.sub(r"^const-string/jumbo\b", "const-string", line)
    line = re.sub(r"^const/(?:4|16)\b", "const", line)
    line = re.sub(r"^goto/(?:16|32)\b", "goto", line)
    line = re.sub(r"^(invoke-[\w-]+)/range \{([vp]\d+) \.\. \2\}", r"\1 {\2}", line)
    return line


@dataclass(frozen=True)
class Instruction:
    text: str
    start: int
    end: int


def method_code(method):
    instructions, labels, catches = [], {}, []
    count = None
    header = clean(method.splitlines()[0])
    descriptor = re.search(r"\(([^)]*)\)", header)[1]
    parameter_words = 0 if " static " in " " + header + " " else 1
    for item in re.findall(r"\[*(?:L[^;]+;|[ZBCSIFJD])", descriptor):
        parameter_words += 2 if item in ("J", "D") else 1
    offset = 0
    annotation_depth = 0
    for raw in method.splitlines(keepends=True):
        line = clean(raw)
        if line.startswith((".annotation ", ".subannotation ")):
            annotation_depth += 1
        elif line in (".end annotation", ".end subannotation"):
            if not annotation_depth:
                raise ValueError("unmatched annotation end")
            annotation_depth -= 1
        elif annotation_depth:
            pass  # Annotations are retained metadata, never executable instructions.
        elif not line or line.startswith((".method ", ".end method", *DEBUG)):
            pass
        elif line.startswith((".locals ", ".registers ")):
            if count is not None:
                raise ValueError("multiple method register declarations")
            value = int(line.split()[1], 0)
            count = value if line.startswith(".locals ") else value - parameter_words
        elif line.startswith(":"):
            if not re.fullmatch(r":[A-Za-z_][\w]*", line) or line in labels:
                raise ValueError("unknown or duplicate method label")
            labels[line] = len(instructions)
        elif line.startswith(".catch "):
            match = re.fullmatch(r"\.catch (L[^ ]+;) \{(:\w+) \.\. (:\w+)\} (:\w+)", line)
            if not match:
                raise ValueError("unknown exception handler structure")
            catches.append(match.groups())
        elif line.startswith(".catchall "):
            match = re.fullmatch(r"\.catchall \{(:\w+) \.\. (:\w+)\} (:\w+)", line)
            if not match:
                raise ValueError("unknown catchall structure")
            catches.append(("*", *match.groups()))
        elif line.startswith("."):
            raise ValueError("unsupported SLA method directive: " + line)
        else:
            instructions.append(Instruction(line, offset, offset + len(raw)))
        offset += len(raw)
    if annotation_depth:
        raise ValueError("unterminated method annotation")
    if count is None or count < 0:
        raise ValueError("missing or invalid register declaration")
    return instructions, labels, catches, count


def signature(method, omit=()):
    """Instruction/branch graph, independent of labels, debug lines and layout."""
    instructions, labels, catches, locals_count = method_code(method)
    omitted = set(omit)

    def target(label):
        if label not in labels:
            raise ValueError("undefined method label: " + label)
        return sum(i not in omitted for i in range(labels[label]))

    rows = []
    for index, instruction in enumerate(instructions):
        if index in omitted:
            continue
        chunks = re.split(r'("(?:[^"\\]|\\.)*")', instruction.text)
        for part in range(0, len(chunks), 2):
            chunks[part] = LABEL_RE.sub(lambda match: "@" + str(target(match[1])), chunks[part])
        rows.append("".join(chunks))
    # DEX try_items are non-overlapping: reassembly splits an outer catchall
    # around a nested typed catch. Adjacent equal handler ranges are equivalent.
    ranges = {}
    for kind, start, end, handler in catches:
        ranges.setdefault((kind, target(handler)), []).append((target(start), target(end)))
    normalized_catches = []
    for (kind, handler), intervals in ranges.items():
        merged = []
        for start, end in sorted(intervals):
            if merged and start == merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
            else:
                merged.append((start, end))
        normalized_catches.extend((kind, start, end, handler) for start, end in merged)
    return locals_count, tuple(rows), tuple(sorted(normalized_catches))


def find_method(source, name):
    matches = [match for match in METHOD_RE.finditer(source)
               if clean(match[0].splitlines()[0]).split()[-1] == name]
    if len(matches) != 1:
        raise ValueError("expected exactly one " + name)
    return matches[0]


def locate(method):
    instructions, labels, catches, registers = method_code(method)
    rows = [item.text for item in instructions]
    calls = [index for index, row in enumerate(rows) if row == CALL]
    if len(calls) != 1:
        raise ValueError("expected one original HIDL acquisition")
    index = calls[0]
    if index + 2 >= len(rows):
        raise ValueError("HIDL result/null-fallback relation changed")
    result = re.fullmatch(r"move-result-object (v\d+)", rows[index + 1])
    if not result:
        raise ValueError("HIDL result register changed")
    reg = result[1]
    if int(reg[1:]) >= registers:
        raise ValueError("HIDL result is outside local registers")
    branch = re.fullmatch(r"if-eqz " + reg + r", (:\w+)", rows[index + 2])
    if not branch or branch[1] not in labels:
        raise ValueError("HIDL null fallback changed")
    fallback = branch[1]
    fallback_index = labels[fallback]
    if fallback_index <= index + 2:
        raise ValueError("HIDL fallback has an unsupported direction")
    required = ("->mSlaAidlService:", "Landroid/os/IBinder;->linkToDeath(",
                HIDL + "->linkToDeath(", '"ensureSlaHalLocked: failed"')
    if not all(any(token in row for row in rows) for token in required):
        raise ValueError("original AIDL/death/error paths not recognized")
    if not rows[fallback_index].endswith(', "ensureSlaHalLocked: HAL not yet available"'):
        raise ValueError("original unavailable branch changed")
    if not any(kind == "Ljava/lang/Exception;" and labels[start] <= index < labels[end]
               and '"ensureSlaHalLocked: failed"' in "\n".join(rows[labels[handler]:])
               for kind, start, end, handler in catches):
        raise ValueError("original HIDL exception path not recognized")
    # AIDL lookup must precede HIDL and retain its own null-to-HIDL edge.
    aidl_call = "Landroid/os/ServiceManager;->getService(Ljava/lang/String;)Landroid/os/IBinder;"
    aidl = [i for i, row in enumerate(rows[:index]) if aidl_call in row]
    if len(aidl) != 1 or aidl[0] + 2 >= index:
        raise ValueError("original AIDL lookup changed")
    binder = re.fullmatch(r"move-result-object (v\d+)", rows[aidl[0] + 1])
    aidl_branch = re.fullmatch(r"if-eqz (v\d+), (:\w+)", rows[aidl[0] + 2])
    if not binder or not aidl_branch or binder[1] != aidl_branch[1]:
        raise ValueError("AIDL result/null relationship changed")
    entry = labels.get(aidl_branch[2])
    if entry != index:
        raise ValueError("AIDL null no longer enters the recognized HIDL path")
    return instructions, labels, index, reg, fallback


def transform(source):
    sla_logging.install(sys.modules[__name__])
    return sla_logging.transform(source)


def safe_path(path, root):
    path, root = path.absolute(), root.absolute()
    if not path.is_relative_to(root):
        raise ValueError("path leaves declared root: " + str(path))
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError("symlink input is unsupported: " + str(item))
        if item == root:
            break
    return path


def class_file(decoded, descriptor, optional=False):
    relative = descriptor[1:-1] + ".smali"
    matches = sorted(decoded.glob("smali*/" + relative))
    if len(matches) > 1:
        raise ValueError("multiple class definitions across DEX entries: " + descriptor)
    if not matches:
        if optional:
            return None
        raise ValueError("current carrier lacks " + descriptor)
    target = safe_path(matches[0], decoded)
    if not target.is_file():
        raise ValueError("class input is not a regular file")
    return target


def read_entries(entries):
    safe_path(entries, entries.parent)
    if not entries.exists():
        return []
    rows = entries.read_text(encoding="utf-8").splitlines()
    if any(row and not DEX_RE.fullmatch(row) for row in rows):
        raise ValueError("unsupported existing changed.entries item")
    return list(dict.fromkeys(row for row in rows if row))


def patch_decoded(decoded, record, entries):
    decoded, record, entries = map(Path, (decoded, record, entries))
    previous = read_entries(entries)
    target = class_file(decoded, CLASS)
    changed, patch_text = [], ""
    if target is None:
        state = "missing_target_skipped"
        print("warning: SLA target absent; only SLA transform skipped", file=sys.stderr)
    else:
        before = target.read_text(encoding="utf-8")
        after, state = transform(before)
        sla_logging.validate_hidl(decoded)
        prefix = target.relative_to(decoded).parts[0]
        if not re.fullmatch(r"smali(?:_classes(?:[2-9]|[1-9][0-9]+))?", prefix):
            raise ValueError("unrecognized DEX folder")
        dex = "classes.dex" if prefix == "smali" else prefix[6:] + ".dex"
        if before != after:
            changed = [dex]
        patch_text = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                               fromfile="a/" + target.relative_to(decoded).as_posix(),
                                               tofile="b/" + target.relative_to(decoded).as_posix()))
    cumulative = list(dict.fromkeys(previous + changed))
    result = {"state": state, "changed_dex": changed, "existing_changed_entries": previous,
              "cumulative_changed_entries": cumulative,
              "target": str(target.relative_to(decoded)) if target else None,
              "behavior": "every original acquisition/catch/return retained; every failed attempt E; only strict identical lookup stacks reduced within 30s and <=5s gaps",
              "device_tested": False}
    # All semantic and dependency validation precedes writes to decoded code.
    record.mkdir(parents=True, exist_ok=True)
    entries.parent.mkdir(parents=True, exist_ok=True)
    if changed:
        target.write_text(after, encoding="utf-8", newline="\n")
    entries.write_text("".join(row + "\n" for row in cumulative), encoding="utf-8", newline="\n")
    (record / "sla-capability.patch").write_text(patch_text, encoding="utf-8", newline="\n")
    (record / "sla-capability.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    parser.add_argument("record", type=Path)
    parser.add_argument("entries", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(patch_decoded(args.decoded, args.record, args.entries), ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print("SLA capability: " + str(error), file=sys.stderr)
        return 1


sla_logging.install(sys.modules[__name__])


if __name__ == "__main__":
    raise SystemExit(main())
