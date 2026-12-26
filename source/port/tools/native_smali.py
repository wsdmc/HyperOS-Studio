"""Small semantic helpers for ROM-owned Java payloads and existing DEX sessions."""
from pathlib import Path
import concurrent.futures
import difflib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile

METHOD = re.compile(r"^\.method[^\n]*\n.*?^\.end method[^\n]*", re.M | re.S)
_CONST_STRING_RE = re.compile(r"(?m)^(    const-string)(?= )")
_STRING_WIDEN_THRESHOLD = 58000


def _find_rg():
    rg = shutil.which("rg")
    if rg:
        return rg
    rt = os.environ.get("OP13_RUNTIME_ROOT")
    if rt:
        cand = Path(rt) / ("tools/bin/rg.exe" if os.name == "nt" else "tools/bin/rg")
        if cand.is_file():
            return str(cand)
    return None


def _get_raw_open():
    compat = sys.modules.get("win_native_compat")
    orig = getattr(compat, "_ORIG_OPEN", None) if compat is not None else None
    return orig if callable(orig) else open


def _get_raw_scandir():
    compat = sys.modules.get("win_native_compat")
    orig = getattr(compat, "_ORIG_SCANDIR", None) if compat is not None else None
    return orig if callable(orig) else os.scandir


def smali_roots(decoded):
    """Return sorted smali* subdirectories of a decoded APK/JAR."""
    decoded = Path(decoded)
    scandir = _get_raw_scandir()
    roots = []
    try:
        with scandir(decoded) as it:
            for entry in it:
                if entry.name.startswith("smali") and entry.is_dir(follow_symlinks=False):
                    roots.append(Path(entry.path))
    except OSError:
        return []
    roots.sort()
    return roots


def iter_smali_files(roots):
    """Fast recursive .smali enumeration using raw os.scandir."""
    scandir = _get_raw_scandir()
    result = []
    for root in roots:
        root_str = os.fspath(root)
        if not os.path.isdir(root_str):
            continue
        stack = [root_str]
        while stack:
            cur = stack.pop()
            try:
                it = scandir(cur)
            except OSError:
                continue
            with it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.name.endswith(".smali"):
                            result.append(Path(entry.path))
                    except OSError:
                        continue
    result.sort()
    return result


def rg_smali_files(roots, patterns, *, fixed=True):
    """Return sorted .smali paths under roots matching any pattern via rg, with scandir fallback."""
    roots = [Path(r) for r in roots if Path(r).is_dir()]
    if not roots or not patterns:
        return []
    rg = _find_rg()
    if rg:
        cmd = [rg, "-l", "--no-ignore", "--hidden"]
        if fixed:
            cmd.append("-F")
        for pat in patterns:
            cmd.extend(["-e", pat])
        cmd.extend(["-g", "*.smali", "--", *map(str, roots)])
        proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True)
        if proc.returncode in (0, 1):
            return sorted(Path(line) for line in proc.stdout.splitlines() if line)
    raw_open = _get_raw_open()
    compiled = None if fixed else [re.compile(p, re.M) for p in patterns]
    matched = []
    for path in iter_smali_files(roots):
        try:
            with raw_open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if fixed:
            if any(p in text for p in patterns):
                matched.append(path)
        else:
            if any(rx.search(text) for rx in compiled):
                matched.append(path)
    return matched


def one(items, description):
    items=list(items)
    if len(items)!=1: raise RuntimeError(f"{description}: expected one, got {len(items)}")
    return items[0]

def class_file(decoded, suffix):
    decoded = Path(decoded)
    if any(ch in suffix for ch in ("*", "?", "[")):
        return one(decoded.glob("smali*/"+suffix), suffix)
    matches = [root / suffix for root in smali_roots(decoded) if (root / suffix).is_file()]
    return one(matches, suffix)

def methods(text, signature):
    return [m for m in METHOD.finditer(text) if re.search(r"(?:^| )"+re.escape(signature)+r"$",m.group().splitlines()[0])]

def edit_method(text, signature, transform):
    m=one(methods(text,signature),signature)
    return text[:m.start()]+transform(m.group())+text[m.end():]

def prepend(body, code):
    if _SHADOW_START in body:
        offset = after_register_shadow(body)
        return body[:offset] + "\n" + code + "\n" + body[offset:]
    m=one(re.finditer(r"(?m)^    \.(?:locals|registers) \d+[^\n]*\n",body),"register declaration")
    return body[:m.end()]+"\n"+code+"\n"+body[m.end():]


def _parameter_types(body):
    header = body.splitlines()[0]
    signature = one(re.findall(r"\(([^)]*)\)\S+", header), "method parameter descriptor")
    result = [] if re.search(r"\bstatic\b", header) else ["L"]
    offset = 0
    while offset < len(signature):
        start = offset
        while offset < len(signature) and signature[offset] == "[":
            offset += 1
        if offset >= len(signature):
            raise RuntimeError("Incomplete array parameter descriptor")
        kind = signature[offset]
        if kind == "L":
            end = signature.find(";", offset)
            if end < 0:
                raise RuntimeError("Incomplete reference parameter descriptor")
            offset = end + 1
        elif kind in "ZBSCIFJD":
            offset += 1
        else:
            raise RuntimeError("Invalid parameter descriptor")
        result.append("L" if signature[start] == "[" or kind == "L" else kind)
    return result


def register_layout(body):
    """Return physical register boundaries, including wide parameter words."""
    match = one(re.finditer(r"(?m)^\s*\.(locals|registers)\s+(\d+)\s*(?:#[^\n]*)?$", body),
                "method register declaration")
    types = _parameter_types(body)
    words = sum(2 if kind in ("J", "D") else 1 for kind in types)
    count = int(match[2])
    locals_count = count if match[1] == "locals" else count - words
    if locals_count < 0 or locals_count + words > 65535:
        raise RuntimeError("Invalid method register count")
    return {"locals": locals_count, "total": locals_count + words,
            "parameter_words": words, "parameter_types": types,
            "directive": match[1]}


def _code_segments(line):
    # Registers in strings, comments and member names are never operands.
    return re.split(r'("(?:\\.|[^"\\])*"|#[^\n]*)', line)


_REGISTER = re.compile(r"(?<![\w$/>:;])([vp])(\d+)(?![\w$/:;])")
_SHADOW_START = "# romcompat-register-shadow-start"
_SHADOW_END = "# romcompat-register-shadow-end"


def code_start(body):
    """First executable instruction/label, after annotations and debug metadata."""
    depth = 0
    offset = 0
    for line in body.splitlines(keepends=True):
        text = line.strip()
        if text.startswith((".annotation", ".subannotation")):
            depth += 1
        elif text.startswith((".end annotation", ".end subannotation")):
            depth -= 1
        elif depth == 0 and text and not text.startswith((".", "#")):
            return offset
        offset += len(line)
    raise RuntimeError("Method has no executable body")


def after_register_shadow(body):
    """Insertion offset after allocator prologues and before stock execution."""
    offset = code_start(body)
    # code_start skips the start comment and points at the first shadow move.
    while _SHADOW_START in body[:offset + 1]:
        start = body.rfind(_SHADOW_START, 0, offset + 1)
        previous_end = body.rfind(_SHADOW_END, 0, offset + 1)
        if start < previous_end:
            break
        end = body.find(_SHADOW_END, offset)
        if end < 0:
            raise RuntimeError("Incomplete register shadow prologue")
        offset = body.find("\n", end)
        if offset < 0:
            raise RuntimeError("Register shadow has no following method body")
        offset += 1
        following = re.match(r"\s*" + re.escape(_SHADOW_START), body[offset:])
        if following:
            offset += following.end()
        else:
            break
    return offset


def reserve_locals(body, count):
    """Reserve fresh scratch words without changing existing instruction indices.

    Original pN operands become their old physical vN aliases. Incoming arguments
    are copied into those aliases before any original code. This also preserves
    explicit vN parameter aliases and invoke/range blocks spanning local/parameter
    boundaries, without pushing old 4-bit operands over their encoding limit.

    Returned scratch names may require /range or wider instruction forms. Callers
    must validate encoding limits for new code; this helper never rewrites the
    original opcode semantics to hide an unsupported insertion.
    """
    if type(count) is not int or count < 1:
        raise RuntimeError("Scratch register count must be a positive integer")
    layout = register_layout(body)
    total = layout["total"]
    words = layout["parameter_words"]
    new_locals = total + count
    if new_locals + words > 65535:
        raise RuntimeError("Scratch allocation exceeds DEX register limit")
    output = []
    depth = 0
    for line in body.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith((".annotation", ".subannotation")):
            depth += 1
        if depth or stripped.startswith((".method", ".param", ".end param")):
            output.append(line)
        else:
            pieces = _code_segments(line)
            for index in range(0, len(pieces), 2):
                def remap(match):
                    number = int(match[2])
                    if match[1] == "p":
                        if number >= words:
                            raise RuntimeError("Parameter register outside method descriptor")
                        return "v" + str(layout["locals"] + number)
                    if number >= total:
                        raise RuntimeError("Existing register outside declared method frame")
                    return match.group()
                pieces[index] = _REGISTER.sub(remap, pieces[index])
            output.append("".join(pieces))
        if stripped.startswith((".end annotation", ".end subannotation")):
            depth -= 1
    updated = "".join(output)
    declaration = one(re.finditer(r"(?m)^(\s*)\.(locals|registers)\s+\d+[^\n]*", updated),
                      "method register declaration")
    size = new_locals if declaration[2] == "locals" else new_locals + words
    updated = updated[:declaration.start()] + declaration[1] + "." + declaration[2] + " " + str(size) + updated[declaration.end():]
    copies = []
    word = 0
    for kind in layout["parameter_types"]:
        destination = layout["locals"] + word
        source = new_locals + word
        opcode = "move-object" if kind == "L" else "move-wide" if kind in ("J", "D") else "move"
        if destination <= 15 and source <= 15:
            pass
        elif destination <= 255:
            opcode += "/from16"
        else:
            opcode += "/16"
        copies.append(f"    {opcode} v{destination}, p{word}")
        word += 2 if kind in ("J", "D") else 1
    if copies:
        offset = code_start(updated)
        # A repeated allocation adds a complete prologue before the prior one.
        # Never nest it between an older start marker and its moves.
        open_start = updated.rfind(_SHADOW_START, 0, offset + 1)
        closed_end = updated.rfind(_SHADOW_END, 0, offset + 1)
        if open_start > closed_end:
            offset = updated.rfind("\n", 0, open_start) + 1
        block = "    " + _SHADOW_START + "\n" + "\n".join(copies) + "\n    " + _SHADOW_END + "\n"
        updated = updated[:offset] + block + updated[offset:]
    return updated, ["v" + str(total + index) for index in range(count)]


def unique_label(body, stem):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stem):
        raise RuntimeError("Invalid injected label stem")
    labels = set(re.findall(r"(?m)^\s*:([A-Za-z0-9_$]+)\s*$", body))
    candidate = stem
    index = 0
    while candidate in labels:
        index += 1
        candidate = stem + "_" + str(index)
    return ":" + candidate


def entry_for(path, decoded):
    root=Path(path).relative_to(decoded).parts[0]
    if root=="smali":return "classes.dex"
    return one(re.findall(r"smali_(classes\d+)",root),"smali root")+".dex"

def record(session, path, before, after, report):
    if before==after:return
    path.write_text(after)
    session=Path(session);entry=entry_for(path,session/"decoded")
    entries=session/"changed.entries"
    old=set(entries.read_text().splitlines()) if entries.exists() else set()
    old.add(entry);entries.write_text("\n".join(sorted(old))+"\n")
    report.mkdir(parents=True,exist_ok=True)
    rel=path.relative_to(session/"decoded").as_posix()
    (report/(rel.replace("/","__")+".patch")).write_text("".join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile=rel,tofile=rel)))

def helper_root(session, owner):
    """Keep helper references away from a nearly full existing DEX index table."""
    import struct
    session=Path(session);decoded=session/"decoded"
    own=Path(owner).relative_to(decoded).parts[0]
    own_entry=entry_for(owner,decoded)
    with zipfile.ZipFile(session/"original.archive") as z:
        tables={}
        for info in z.infolist():
            if not re.fullmatch(r"classes(?:[0-9]+)?\.dex",info.filename):continue
            data=z.read(info.filename)
            tables[info.filename]=max(struct.unpack_from("<I",data,offset)[0] for offset in (0x40,0x50,0x58))
    # A helper needs both definitions and its referenced fields/methods.
    if tables.get(own_entry,65535)<64000:return decoded/own
    entry=min(tables,key=lambda name:(tables[name],name))
    return decoded/("smali" if entry=="classes.dex" else "smali_"+entry[:-4])

def install_helpers(session, owner, payload, report):
    session=Path(session);decoded=session/"decoded";root=helper_root(session,owner)
    for src in sorted(Path(payload).glob("smali*/**/*.smali")):
        rel=src.relative_to(Path(payload)/src.relative_to(payload).parts[0])
        # Move only our own helper classes if an earlier build used the owner DEX.
        for old in decoded.glob("smali*/"+rel.as_posix()):
            if old.parent== (root/rel).parent:continue
            record(session,old,old.read_text(),"",Path(report));old.unlink()
        dst=root/rel;dst.parent.mkdir(parents=True,exist_ok=True)
        record(session,dst,dst.read_text() if dst.exists() else "",src.read_text(),Path(report))


def build_helpers(port, sources, output):
    port=Path(port);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    classes=output/"classes"; classes.mkdir(exist_ok=True)
    dex=output/"dex";dex.mkdir(exist_ok=True)
    sdk=Path(os.environ.get("PORT_ANDROID_JAR",port/"host_tools/android-sdk37/android.jar"))
    default_d8 = port / ("host_tools/android-build-tools/d8.cmd" if os.name == "nt" else "host_tools/android-build-tools/d8")
    d8=Path(os.environ.get("PORT_D8",default_d8))
    if os.name == "nt" and d8.name == "d8" and d8.with_suffix(".cmd").is_file():
        d8 = d8.with_suffix(".cmd")
    commands=[["javac","-encoding","UTF-8","--release","8","-cp",str(sdk),"-d",str(classes)]+[str(x) for x in sources]]
    subprocess.run(commands[0],check=True)
    jar=output/"helper-classes.jar"
    with zipfile.ZipFile(jar,"w") as z:
        for f in sorted(classes.rglob("*.class")):z.write(f,f.relative_to(classes).as_posix())
    d8_cmd=(["java","-Dfile.encoding=UTF-8","-Xmx768m","-XX:TieredStopAtLevel=1","-cp",str(d8),"com.android.tools.r8.D8"] if d8.suffix==".jar" else [str(d8)])
    commands.append(d8_cmd+["--min-api","33","--lib",str(sdk),"--output",str(dex),str(jar)])
    subprocess.run(commands[-1],check=True)
    archive=output/"helper.jar"
    with zipfile.ZipFile(archive,"w") as z:z.write(dex/"classes.dex","classes.dex")
    commands.append(["java","-Dfile.encoding=UTF-8","-Xmx768m","-XX:TieredStopAtLevel=1","-jar",str(port/"host_tools/apktool_3.0.3.jar"),"d","-f","-r","-o",str(output/"decoded"),str(archive)])
    subprocess.run(commands[-1],check=True)
    (output/"build.json").write_text(json.dumps({"commands":commands,"exit_code":0,"new_signature":False},indent=2))
    return output/"decoded"


def _dex_string_ids_size(zf, entry):
    if zf is None:
        return None
    try:
        with zf.open(entry) as stream:
            header = stream.read(0x3C)
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    if len(header) >= 0x3C and header[:4] == b"dex\n":
        return struct.unpack_from("<I", header, 0x38)[0]
    return None


def widen_strings(session, report, archive=None):
    """Use the full string-index opcode in modified DEX files before assembly.

    Adding named helper references can move an existing string above 65535.
    The jumbo form keeps the same value and avoids the assembler's 16-bit limit.
    """
    session=Path(session)
    changed=session/"changed.entries"
    counts={}
    if not changed.exists(): return counts
    decoded = session / "decoded"
    archive_path = Path(archive) if archive is not None else decoded.parent / "original.archive"
    raw_open = _get_raw_open()

    def _widen_one(path):
        with raw_open(path, "r", encoding="utf-8") as fh:
            before = fh.read()
        after, n = _CONST_STRING_RE.subn(r"\1/jumbo", before)
        if n:
            with raw_open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(after)
        return n

    zf = None
    try:
        if archive_path.is_file():
            try:
                zf = zipfile.ZipFile(archive_path)
            except (OSError, zipfile.BadZipFile):
                zf = None
        seen = set()
        for entry in changed.read_text().splitlines():
            if not re.fullmatch(r"classes(?:[0-9]+)?\.dex", entry) or entry in seen:
                continue
            seen.add(entry)
            str_count = _dex_string_ids_size(zf, entry)
            if str_count is not None and str_count < _STRING_WIDEN_THRESHOLD:
                counts[entry] = 0
                continue
            root = decoded / ("smali" if entry == "classes.dex" else "smali_" + entry[:-4])
            if not root.is_dir():
                counts[entry] = 0
                continue
            candidates = rg_smali_files([root], ["    const-string "], fixed=True)
            if len(candidates) >= 32:
                workers = min(8, max(2, os.cpu_count() or 4))
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                    count = sum(pool.map(_widen_one, candidates))
            else:
                count = sum(_widen_one(p) for p in candidates)
            counts[entry] = count
    finally:
        if zf is not None:
            zf.close()
    report=Path(report);report.mkdir(parents=True,exist_ok=True)
    (report/"jumbo-strings.json").write_text(json.dumps(counts,indent=2))
    return counts

def set_version_code(session, value, report):
    """Set the manifest and Apktool version input together; preserve versionName."""
    import xml.etree.ElementTree as ET
    if type(value) is not int or not 1 <= value <= 2147483647:
        raise ValueError("versionCode must fit the Android positive signed integer")
    session=Path(session);report=Path(report);decoded=session/"decoded"
    manifest=decoded/"AndroidManifest.xml";metadata=decoded/"apktool.yml"
    before=manifest.read_text();yaml=metadata.read_text()
    root=ET.fromstring(before)
    pattern=r"(?m)^(  versionCode:)[^\n]*$"
    if len(re.findall(pattern,yaml))!=1:raise RuntimeError("Apktool versionInfo changed")
    updated_yaml=re.sub(pattern,lambda m:m[1]+" "+str(value),yaml)
    tag=one(re.finditer(r"<manifest\b[^>]*>",before),"manifest root")
    opening=tag.group()
    if "android:versionCode=" in opening:
        opening=re.sub(r'android:versionCode="[^"]*"',f'android:versionCode="{value}"',opening)
    else:opening=opening[:-1]+f' android:versionCode="{value}">'
    after=before[:tag.start()]+opening+before[tag.end():]
    ET.fromstring(after)
    manifest.write_text(after);metadata.write_text(updated_yaml)
    entries=session/"changed.entries"
    selected=set(entries.read_text().splitlines()) if entries.exists() else set()
    selected.add("AndroidManifest.xml");entries.write_text("\n".join(sorted(selected))+"\n")
    report.mkdir(parents=True,exist_ok=True)
    (report/"version-code.json").write_text(json.dumps({
        "package":root.get("package"),"versionCode":value,
        "versionName":"preserved","purpose":"reject ordinary lower-version updates",
        "same_version_or_forced_downgrade_blocked":False},indent=2))
    (report/"version-code.patch").write_text("".join(
        difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile="AndroidManifest.xml",tofile="AndroidManifest.xml"))+"".join(
        difflib.unified_diff(yaml.splitlines(True),updated_yaml.splitlines(True),fromfile="apktool.yml",tofile="apktool.yml")))

def class_owners(archive):
    """Read class definitions only, to replace prior helper DEX on a repeat run."""
    import struct
    owners={}
    def uleb(data,offset):
        value=0;shift=0
        while True:
            part=data[offset];offset+=1;value|=(part&127)<<shift
            if not part&128:return value,offset
            shift+=7
            if shift>35:raise RuntimeError("Invalid DEX ULEB128")
    with zipfile.ZipFile(archive) as zipped:
        for entry in zipped.namelist():
            if not re.fullmatch(r"classes(?:[0-9]+)?\.dex",entry):continue
            data=zipped.read(entry)
            if len(data)<112 or data[:4]!=b"dex\n":raise RuntimeError("Invalid DEX header")
            string_count,string_offset=struct.unpack_from("<II",data,0x38)
            type_count,type_offset=struct.unpack_from("<II",data,0x40)
            class_count,class_offset=struct.unpack_from("<II",data,0x60)
            for index in range(class_count):
                type_id=struct.unpack_from("<I",data,class_offset+32*index)[0]
                if type_id>=type_count:raise RuntimeError("Invalid DEX class index")
                string_id=struct.unpack_from("<I",data,type_offset+4*type_id)[0]
                if string_id>=string_count:raise RuntimeError("Invalid DEX type descriptor")
                offset=struct.unpack_from("<I",data,string_offset+4*string_id)[0]
                _,offset=uleb(data,offset)
                descriptor=data[offset:data.index(b"\0",offset)].decode("utf-8")
                if descriptor in owners:raise RuntimeError("Duplicate class definition: "+descriptor)
                owners[descriptor]=entry
    return owners


def semantic_rows(body):
    """Instruction/payload rows with offsets; debug metadata and comments excluded."""
    rows = []
    offset = 0
    depth = 0
    for line in body.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith((".annotation", ".subannotation")):
            depth += 1
        if depth:
            if stripped.startswith((".end annotation", ".end subannotation")):
                depth -= 1
            offset += len(line)
            continue
        pieces = _code_segments(line)
        value = "".join(piece for piece in pieces if not piece.startswith("#")).strip()
        if value and not value.startswith("#"):
            if not value.startswith(".") or value.startswith((
                    ".catch", ".packed-switch", ".sparse-switch", ".array-data",
                    ".end packed-switch", ".end sparse-switch", ".end array-data")):
                rows.append((offset, offset + len(line), value))
        offset += len(line)
    return rows


def canonical_code(body):
    """Executable comparison preserving switch edges, independent of debug labels."""
    rows = semantic_rows(body)
    labels, executable = {}, []
    in_payload = False
    for _, _, row in rows:
        if row == "nop":
            continue
        if re.fullmatch(r":[\w.$-]+", row) and not in_payload:
            labels[row] = len(executable)
            continue
        executable.append(row)
        if row.startswith((".packed-switch ", ".sparse-switch ", ".array-data ")):
            in_payload = True
        elif row.startswith((".end packed-switch", ".end sparse-switch", ".end array-data")):
            in_payload = False
    result = []
    for row in executable:
        parts = _code_segments(row)
        for n in range(0, len(parts), 2):
            parts[n] = re.sub(r"(?<![\w/;])(:[\w.$-]+)",
                              lambda m: "@i" + str(labels[m[1]]) if m[1] in labels else m[1], parts[n])
            parts[n] = parts[n].replace("const-string/jumbo ", "const-string ")
            parts[n] = re.sub(r"^goto/(?:16|32) ", "goto ", parts[n])
            parts[n] = re.sub(r"\s+", " ", parts[n])
        result.append("".join(parts))
    return result


def code_prefix(body, snippet):
    expected = canonical_code(snippet)
    return canonical_code(body)[:len(expected)] == expected


def guarded_helper(body, target, branch):
    """Validate a single helper call and its result/early-return continuation."""
    rows = [row for row in semantic_rows(body)]
    calls = [(i, row) for i, row in enumerate(rows)
             if row[2].startswith("invoke-") and row[2].endswith(", " + target)]
    index, call = one(calls, "owned helper call " + target)
    tail = rows[index + 1:index + 5]
    if len(tail) != 4:
        raise RuntimeError("Incomplete owned helper gate")
    result = re.fullmatch(r"move-result ([vp]\d+)", tail[0][2])
    jump = re.fullmatch(re.escape(branch) + r" ([vp]\d+), (:[\w.$-]+)", tail[1][2])
    if not result or not jump or result[1] != jump[1] or tail[2][2] != "return-void" or tail[3][2] != jump[2]:
        raise RuntimeError("Owned helper gate result/continuation changed")
    if sum(len(re.findall(re.escape(jump[2]) + r"(?![\w.$-])", row[2])) for row in rows) != 2:
        raise RuntimeError("Owned helper gate label has external callers")
    return call, result[1]
