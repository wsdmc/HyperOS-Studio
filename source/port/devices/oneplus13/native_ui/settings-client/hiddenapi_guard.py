"""Read-only DEX 039/040 member/policy comparison for a framework JAR candidate.

Use original MUTF-8 bytes as identity so spelling, including unusual names, is
never normalized. The raw hiddenapi ULEB is compared, including unknown bits.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from struct import unpack_from
import zipfile


def read_uleb(data, pos):
    value = 0
    for shift in range(0, 35, 7):
        b = data[pos]
        pos += 1
        value |= (b & 127) << shift
        if b < 128:
            return value, pos
    raise ValueError("Invalid ULEB128")


def inspect(data):
    if data[:4] != b"dex\n" or data[4:7] not in (b"039", b"040"):
        raise ValueError("Unsupported input DEX version")
    def u4(offset):
        return unpack_from("<I", data, offset)[0]
    def u2(offset):
        return unpack_from("<H", data, offset)[0]
    pairs = [unpack_from("<II", data, off) for off in (56, 64, 72, 80, 88, 96)]
    strings = []
    for i in range(pairs[0][0]):
        _, start = read_uleb(data, u4(pairs[0][1] + 4 * i))
        strings.append(data[start:data.index(0, start)])
    types = [strings[u4(pairs[1][1] + 4*i)] for i in range(pairs[1][0])]
    protos = []
    for i in range(pairs[2][0]):
        _, ret, params = unpack_from("<III", data, pairs[2][1] + 12*i)
        par = b"".join(types[u2(params+4+2*j)] for j in range(u4(params))) if params else b""
        protos.append(b"(" + par + b")" + types[ret])
    fields = []
    methods = []
    for (n, offset), target, fmt in ((pairs[3], fields, 0), (pairs[4], methods, 1)):
        for i in range(n):
            cls, type_or_proto, name = unpack_from("<HHI", data, offset + 8*i)
            target.append((types[cls], strings[name], protos[type_or_proto] if fmt else b":" + types[type_or_proto]))
    mapstart = u4(52)
    hidden = [o for t, _, n, o in
              (unpack_from("<HHII", data, mapstart+4+12*i) for i in range(u4(mapstart)))
              if t == 0xF000 and n == 1]
    if len(hidden) != 1:
        raise ValueError("Expected one hiddenapi_class_data section")
    start = hidden[0]
    size = u4(start)
    class_count, defs = pairs[5]
    if size < 4 + 4*class_count or start+size > len(data):
        raise ValueError("Bad hiddenapi section extent")
    offsets = [u4(start+4+4*i) for i in range(class_count)]
    ordered = [x for x in offsets if x]
    if ordered != sorted(set(ordered)) or (ordered and not (4+4*class_count <= ordered[0] <= ordered[-1] < size)):
        raise ValueError("Invalid hiddenapi class offsets")
    next_offsets = dict(zip(ordered, ordered[1:]+[size]))
    members = {}
    classes = set()
    for i in range(class_count):
        cd = defs + 32*i
        cls = types[u4(cd)]
        if cls in classes:
            raise ValueError("Duplicate class definition")
        classes.add(cls)
        p = u4(cd+24)
        q = start + offsets[i] if offsets[i] else 0
        if p:
            counts = []
            for _ in range(4):
                n, p = read_uleb(data, p)
                counts.append(n)
            for group, count in enumerate(counts):
                index = 0
                for _ in range(count):
                    diff, p = read_uleb(data, p)
                    index += diff
                    access, p = read_uleb(data, p)
                    if group >= 2:
                        _, p = read_uleb(data, p)
                    member = (fields if group < 2 else methods)[index]
                    if member[0] != cls or member in members:
                        raise ValueError("Invalid/duplicate declared member")
                    flag = 0
                    if q:
                        flag, q = read_uleb(data, q)
                    members[member] = (flag, access, group)
        if q and q != start + next_offsets[offsets[i]]:
            raise ValueError("Class entry does not span exactly its member flags")
    return classes, members


def printable(key):
    return b"".join((key[0], b"->", key[1], key[2])).decode("utf-8", "backslashreplace")


def main():
    par = argparse.ArgumentParser(description=__doc__)
    par.add_argument("original", type=Path)
    par.add_argument("candidate", type=Path)
    args = par.parse_args()
    out = {"input": str(args.original), "candidate": str(args.candidate)}
    with zipfile.ZipFile(args.original) as a, zipfile.ZipFile(args.candidate) as b:
        if sorted(a.namelist()) != sorted(b.namelist()) or len(set(a.namelist())) != len(a.namelist()):
            raise ValueError("Archive entry names differ or duplicate")
        changed = [n for n in a.namelist() if a.read(n) != b.read(n)]
        if not changed or any(not re.fullmatch(r"classes(?:[2-9]|[1-9]\d+)?\.dex", n) for n in changed):
            raise ValueError("Unexpected changed entries: " + repr(changed))
        before_classes, before = set(), {}
        after_classes, after = set(), {}
        for entry in changed:
            entry_before_classes, entry_before = inspect(a.read(entry))
            entry_after_classes, entry_after = inspect(b.read(entry))
            if before_classes & entry_before_classes or after_classes & entry_after_classes:
                raise ValueError("Duplicate class definition across changed DEX entries")
            before_classes.update(entry_before_classes)
            before.update(entry_before)
            after_classes.update(entry_after_classes)
            after.update(entry_after)
    missing = sorted(printable(k) for k in before.keys()-after.keys())
    common = before.keys() & after.keys()
    delta = sorted(printable(k) for k in common if before[k] != after[k])
    differences = {name: sum(before[k][index] != after[k][index] for k in common)
                   for index, name in enumerate(("hiddenapi", "access", "group"))}
    added = {printable(k): list(after[k]) for k in sorted(after.keys()-before.keys())}
    names = {"op13HiddenManufacturerActivity", "op13FilterManufacturerQuery", "op13QueryActivitiesUnfiltered"}
    permissive = any(v != [2, 2, 2] and v != [2, 10, 2] for v in added.values())
    approved = (not missing and not delta and before_classes == after_classes
                and len(added) == 3 and not permissive
                and {k.split("->", 1)[-1].split("(", 1)[0] for k in added} == names
                and all(k.startswith("Landroid/app/ApplicationPackageManager;->") for k in added))
    out.update(changed_entries=changed, classes_before=len(before_classes), classes_after=len(after_classes),
               classes_unchanged=before_classes == after_classes, existing_members=len(before),
               original_raw_hiddenapi_flag_counts=dict(sorted(Counter(v[0] for v in before.values()).items())),
               missing_existing_member_count=len(missing), changed_existing_hiddenapi_access_or_group=len(delta),
               changed_existing_by_property=differences,
               examples=(missing + delta)[:10], added_members_hiddenapi_access_group=added, passed=approved)
    print(json.dumps(out, indent=2))
    return 0 if approved else 1


if __name__ == "__main__":
    raise SystemExit(main())
