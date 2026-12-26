#!/usr/bin/env python3
"""Current-input Mimd name-node guard, without a fixed class name or DEX index."""
from pathlib import Path
import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

METHOD_RE = re.compile(r"(?m)^\.method\b[^\n]*\n.*?^\.end method[^\n]*", re.S)
SUFFIX = '"/memory.mctrl.name"'
HELPER = "op13WriteMctrlNameV2(Ljava/lang/String;Ljava/lang/String;)Z"


class Unsupported(ValueError):
    pass


def safe_path(path, root):
    path, root = Path(path).absolute(), Path(root).resolve()
    if not path.is_relative_to(root):
        raise Unsupported("Path leaves the selected work directory: " + str(path))
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        if current.is_symlink():
            raise Unsupported("Symlink is not an independent build path: " + str(current))
    return path


def atomic_write(path, content):
    path = Path(path)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as target:
            target.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def clean(line):
    return re.sub(r"\s+", " ", line.strip().split(" #", 1)[0])


class Graph:
    """Instruction offsets plus label targets; apktool may rename/alias labels."""
    def __init__(self, method):
        self.method = method
        self.nodes, self.labels, self.catches = [], {}, []
        offset = 0
        for line in method.splitlines(keepends=True):
            value = clean(line)
            if value.startswith(":"):
                self.labels[value] = len(self.nodes)
            elif value.startswith(".catch"):
                self.catches.append(value)
            elif value and not value.startswith((".", "#")):
                self.nodes.append((value, offset, offset + len(line)))
            offset += len(line)

    @property
    def instructions(self):
        return [node[0] for node in self.nodes]

    def canonical(self):
        def normalize(value):
            value = re.sub(r"const-string/jumbo\b", "const-string", value)
            value = re.sub(r"goto/(?:16|32)\b", "goto", value)
            return re.sub(r":[A-Za-z0-9_]+", lambda m: "@" + str(self.labels[m[0]]) if m[0] in self.labels else m[0], value)
        return tuple(map(normalize, self.instructions)), tuple(sorted(map(normalize, self.catches)))

    def target(self, instruction):
        label = instruction.rsplit(", ", 1)[-1].split()[-1]
        if label not in self.labels:
            raise Unsupported("Unrecognized branch target: " + instruction)
        return self.labels[label]


def methods(source):
    return [(match[0], match.start(), match.end()) for match in METHOD_RE.finditer(source)]


def method_signature(method):
    return clean(method.splitlines()[0]).split()[-1]


def helper(owner):
    # Os.write handles a String's UTF-8 bytes exactly, including partial writes.
    # No creation/truncation flags, fake success, or ENOENT cache is introduced.
    return f''' .method private static {HELPER}
    .locals 6

    const/4 v0, 0x0
    :try_start_op13
    sget v1, Landroid/system/OsConstants;->O_WRONLY:I
    sget v2, Landroid/system/OsConstants;->O_CLOEXEC:I
    or-int/2addr v1, v2
    const/4 v2, 0x0
    invoke-static {{p0, v1, v2}}, Landroid/system/Os;->open(Ljava/lang/String;II)Ljava/io/FileDescriptor;
    move-result-object v0
    sget-object v1, Ljava/nio/charset/StandardCharsets;->UTF_8:Ljava/nio/charset/Charset;
    invoke-virtual {{p1, v1}}, Ljava/lang/String;->getBytes(Ljava/nio/charset/Charset;)[B
    move-result-object v1
    array-length v2, v1
    const/4 v3, 0x0
    :op13_write_loop
    if-ge v3, v2, :op13_write_done
    sub-int v4, v2, v3
    invoke-static {{v0, v1, v3, v4}}, Landroid/system/Os;->write(Ljava/io/FileDescriptor;[BII)I
    move-result v4
    if-gtz v4, :op13_write_progress
    new-instance v5, Ljava/io/IOException;
    const-string v4, "memory.mctrl.name write made no progress"
    invoke-direct {{v5, v4}}, Ljava/io/IOException;-><init>(Ljava/lang/String;)V
    throw v5
    :op13_write_progress
    add-int/2addr v3, v4
    goto :op13_write_loop
    :op13_write_done
    const/4 v4, 0x1
    :try_end_op13
    .catch Landroid/system/ErrnoException; {{:try_start_op13 .. :try_end_op13}} :op13_failure
    .catch Ljava/io/IOException; {{:try_start_op13 .. :try_end_op13}} :op13_failure
    .catchall {{:try_start_op13 .. :try_end_op13}} :op13_throw
    goto :op13_close
    :op13_failure
    move-exception v5
    instance-of v1, v5, Landroid/system/ErrnoException;
    if-eqz v1, :op13_error
    move-object v1, v5
    check-cast v1, Landroid/system/ErrnoException;
    iget v1, v1, Landroid/system/ErrnoException;->errno:I
    sget v2, Landroid/system/OsConstants;->ENOENT:I
    if-ne v1, v2, :op13_error
    const-string v1, "MimdManagerServiceImpl"
    new-instance v2, Ljava/lang/StringBuilder;
    const-string v3, "memory.mctrl.name unsupported (ENOENT): "
    invoke-direct {{v2, v3}}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V
    invoke-virtual {{v2, p0}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;
    move-result-object v2
    invoke-virtual {{v2}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;
    move-result-object v2
    invoke-static {{v1, v2}}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I
    goto :op13_failed
    :op13_error
    const-string v1, "MimdManagerServiceImpl"
    const-string v2, "open or write failed, err:"
    invoke-static {{v1, v2, v5}}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
    :op13_failed
    const/4 v4, 0x0
    :op13_close
    if-eqz v0, :op13_return
    :try_start_op13_close
    invoke-static {{v0}}, Landroid/system/Os;->close(Ljava/io/FileDescriptor;)V
    :try_end_op13_close
    .catch Landroid/system/ErrnoException; {{:try_start_op13_close .. :try_end_op13_close}} :op13_close_failure
    goto :op13_return
    :op13_close_failure
    move-exception v5
    const-string v1, "MimdManagerServiceImpl"
    const-string v2, "memory.mctrl.name close failed, err:"
    invoke-static {{v1, v2, v5}}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
    const/4 v4, 0x0
    :op13_return
    return v4
    :op13_throw
    move-exception v5
    if-eqz v0, :op13_rethrow
    :try_start_op13_throw_close
    invoke-static {{v0}}, Landroid/system/Os;->close(Ljava/io/FileDescriptor;)V
    :try_end_op13_throw_close
    .catch Landroid/system/ErrnoException; {{:try_start_op13_throw_close .. :try_end_op13_throw_close}} :op13_throw_close_failure
    goto :op13_rethrow
    :op13_throw_close_failure
    move-exception v1
    invoke-virtual {{v5, v1}}, Ljava/lang/Throwable;->addSuppressed(Ljava/lang/Throwable;)V
    :op13_rethrow
    throw v5
.end method'''.lstrip()


def call_parts(instruction, owner, signature):
    expression = r"invoke-static \{([^}]+)\}, " + re.escape(owner + "->" + signature)
    match = re.fullmatch(expression, instruction)
    return match[1].split(", ") if match else None


def locate(source):
    owner_match = re.search(r"(?m)^\.class .* (L[^;]+;)\s*$", source)
    if not owner_match:
        raise Unsupported("Missing class descriptor")
    owner = owner_match[1]
    app_candidates = [item for item in methods(source) if SUFFIX in item[0]]
    if len(app_candidates) != 1:
        raise Unsupported("Expected one method constructing memory.mctrl.name")
    app = app_candidates[0]
    signature = method_signature(app[0])
    if not signature.endswith("(IILjava/lang/String;Ljava/lang/String;)V") or " static " in app[0].splitlines()[0]:
        raise Unsupported("Unknown process-start parameter contract")
    graph = Graph(app[0])
    code = graph.instructions
    if sum("Lcom/android/internal/os/Zygote;->nativeIsMemcgLegacy()Z" in item for item in code) != 1:
        raise Unsupported("Unknown cgroup version branch")
    if sum('"cgroup.procs"' in item for item in code) != 1 or sum(SUFFIX in item for item in code) != 1:
        raise Unsupported("Unknown cgroup path construction")
    writers = [item for item in methods(source) if "Ljava/io/FileWriter;-><init>(Ljava/lang/String;)V" in item[0]]
    if len(writers) != 1:
        raise Unsupported("Expected one original FileWriter helper")
    writer = writers[0]
    writer_sig = method_signature(writer[0])
    if not writer_sig.endswith("(Ljava/lang/String;Ljava/lang/String;)V") or " static " not in writer[0].splitlines()[0]:
        raise Unsupported("Unknown original write helper contract")
    wcode = Graph(writer[0]).instructions
    required = ["Ljava/io/FileWriter;->write(Ljava/lang/String;)V", "Ljava/io/FileWriter;->close()V",
                '"open or write failed, err:"', "Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;)I"]
    if any(sum(token in item for item in wcode) != 1 for token in required) or ".catch Ljava/io/IOException;" not in writer[0]:
        raise Unsupported("Unknown original write/error behavior")
    return owner, app, graph, writer_sig


def validate_calls(graph, owner, signature, expected):
    calls = []
    code = graph.instructions
    for index, instruction in enumerate(code):
        args = call_parts(instruction, owner, signature)
        if args is None:
            continue
        if len(args) != 2:
            raise Unsupported("Unknown write arguments")
        path, content = args
        if content != "p3":
            continue  # cgroup.procs contains the PID string, not package name.
        if not re.fullmatch(r"v\d+", path) or index < 4:
            raise Unsupported("Unknown name path register")
        if code[index - 2] != f"invoke-virtual {{{path}}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;" or code[index - 1] != f"move-result-object {path}":
            raise Unsupported("Name path is not the checked StringBuilder result")
        if "Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;" not in code[index - 4]:
            raise Unsupported("Name path suffix append is unknown")
        calls.append((index, path))
    if len(calls) != expected:
        raise Unsupported(f"Expected {expected} package-name writes, found {len(calls)}")
    return calls


def require_dead_result(graph, start, register):
    """Reject later reads of the String register overwritten by the boolean."""
    pending, seen = [start], set()
    while pending:
        index = pending.pop()
        if index in seen or index == len(graph.nodes):
            continue
        seen.add(index)
        line = graph.instructions[index]
        opcode = line.split(' ', 1)[0]
        without_strings = re.sub(r'"(?:[^"\\]|\\.)*"', '', line)
        registers = re.findall(r'\b[vp]\d+\b', without_strings)
        # Instructions that overwrite their first register; all other listed
        # registers are inputs. /2addr also reads its first register.
        output = opcode.startswith(('move', 'const', 'new-instance', 'sget', 'iget', 'array-length'))
        reads = registers[1:] if output else registers
        if register in reads:
            raise Unsupported("Name-result register is still live after the gate: " + line)
        if output and registers and registers[0] == register:
            continue
        if opcode.startswith(('return', 'throw')):
            continue
        if opcode.startswith('goto'):
            pending.append(graph.target(line))
        elif opcode.startswith('if-'):
            pending.extend((index + 1, graph.target(line)))
        elif opcode.endswith('switch'):
            raise Unsupported("Unknown switch after name-result gate")
        else:
            pending.append(index + 1)


def uid_setter(source):
    owner, app, graph, _ = locate(source)
    map_access = next(i for i, line in enumerate(graph.instructions) if 'Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;' in line)
    code = graph.instructions
    cast = re.fullmatch(r'check-cast (v\d+), (L[^;]+;)', code[map_access + 2])
    setter = re.fullmatch(r'invoke-virtual \{' + (cast[1] if cast else 'INVALID') + r', p1\}, (L[^;]+;)->([^ (]+\(I\)V)', code[map_access + 4])
    if not cast or not setter or cast[2] != setter[1]:
        raise Unsupported('Unknown AppMsg UID setter data flow')
    return setter[1], setter[2]


def app_uid_field(source, sibling_source):
    descriptor, setter = uid_setter(source)
    found = [method for method, _, _ in methods(sibling_source) if method_signature(method) == setter]
    classes = [clean(line).split()[-1] for line in sibling_source.splitlines()
               if clean(line).startswith('.class ')]
    if len(found) != 1 or classes != [descriptor]:
        raise Unsupported('Unknown current AppMsg setter class')
    class_flags = next(clean(line).split()[1:-1] for line in sibling_source.splitlines()
                       if clean(line).startswith('.class '))
    if len(class_flags) != len(set(class_flags)) or set(class_flags) - {'public', 'final', 'synthetic'}:
        raise Unsupported('Invalid current AppMsg class declaration')
    method = found[0]
    flags = clean(method.splitlines()[0]).split()[1:-1]
    if len(flags) != len(set(flags)) or 'public' not in flags or set(flags) - {'public', 'final', 'synthetic'}:
        raise Unsupported('Unknown current AppMsg setter declaration')
    declarations = [clean(line) for line in method.splitlines()
                    if clean(line).startswith(('.locals', '.registers'))]
    if len(declarations) != 1:
        raise Unsupported('Unknown current AppMsg setter registers')
    declaration = re.fullmatch(r'\.(locals|registers) (\d+)', declarations[0])
    local_count = int(declaration[2]) - (2 if declaration[1] == 'registers' else 0) if declaration else -1
    # iput/iget-object use four-bit register operands, including p0 and p1.
    if not 2 <= local_count <= 14:
        raise Unsupported('Invalid current AppMsg setter register allocation')
    graph = Graph(method)
    code = graph.instructions
    if len(code) != 8:
        raise Unsupported('Unknown current AppMsg UID setter instruction flow')
    lock = re.fullmatch(r'iget-object (v\d+), p0, (' + re.escape(descriptor) + r'->[^\s:]+:Ljava/lang/Object;)', code[0])
    store = re.fullmatch(r'iput p1, p0, (' + re.escape(descriptor) + r'->[^\s:]+:I)', code[2])
    caught = re.fullmatch(r'move-exception (v\d+)', code[5])
    if not lock or not store or not caught:
        raise Unsupported('Unknown current AppMsg UID setter parameter flow')
    lock_register, error_register = lock[1], caught[1]
    if (int(lock_register[1:]) == int(error_register[1:])
            or any(int(register[1:]) >= local_count for register in (lock_register, error_register))
            or code != [code[0], f'monitor-enter {lock_register}', code[2],
                        f'monitor-exit {lock_register}', 'return-void', code[5],
                        f'monitor-exit {lock_register}', f'throw {error_register}']):
        raise Unsupported('Unknown current AppMsg UID setter monitor/rethrow flow')
    # Compare catch targets by instruction index, allowing label names/aliases.
    catch = re.fullmatch(r'\.catchall \{(:[^\s{}]+) \.\. (:[^\s{}]+)\} (:[^\s{}]+)', graph.catches[0]) if len(graph.catches) == 1 else None
    if not catch or tuple(graph.labels.get(label) for label in catch.groups()) != (2, 7, 5):
        raise Unsupported('Unknown current AppMsg UID setter exception flow')
    labels = [clean(line) for line in method.splitlines() if clean(line).startswith(':')]
    if len(labels) != len(set(labels)) or any(not re.fullmatch(r':[A-Za-z0-9_]+', label) for label in labels):
        raise Unsupported('Invalid current AppMsg setter labels')

    def require_field(reference, readable):
        member = reference.split('->', 1)[1]
        name = member.split(':', 1)[0]
        declarations = [clean(line) for line in sibling_source.splitlines()
                        if clean(line).startswith('.field ') and
                        any(token.startswith(name + ':') for token in clean(line).split()[1:])]
        if len(declarations) != 1:
            raise Unsupported('Missing or ambiguous current AppMsg field: ' + member)
        match = re.fullmatch(r'\.field (.*?)' + re.escape(member), declarations[0])
        flags = match[1].split() if match else []
        access = set(flags) & {'public', 'protected', 'private'}
        allowed = {'public', 'protected', 'private', 'final', 'volatile', 'transient', 'synthetic'}
        owner = locate(source)[0]
        same_package = owner.rsplit('/', 1)[0] == descriptor.rsplit('/', 1)[0]
        if (not match or len(flags) != len(set(flags)) or len(access) > 1
                or set(flags) - allowed or {'final', 'volatile'} <= set(flags)
                or readable and ('private' in flags or 'final' in flags
                                 or not same_package and 'public' not in flags)):
            raise Unsupported('Invalid or inaccessible current AppMsg field: ' + member)

    require_field(lock[2], False)
    require_field(store[1], True)
    return store[1]


def transform(source, uid_field=None):
    owner, app, graph, writer_sig = locate(source)
    # Moving the legacy block and retyping its result registers is supported
    # only for the proven straight-line caller. Unknown caller exception edges
    # may observe those registers before/after a throwing assignment, so reject
    # the entire new exception structure before planning any decoded writes.
    if graph.catches or any(item.startswith(('monitor-', 'throw')) for item in graph.instructions):
        raise Unsupported("Unknown caller exception/monitor structure around Mimd name initialization")
    if uid_field is None or not re.fullmatch(r'L[^;]+;->[^:]+:I', uid_field):
        raise Unsupported('Current AppMsg UID setter evidence is required')
    code = graph.instructions
    existing = [item for item in methods(source) if method_signature(item[0]) == HELPER]
    if existing:
        if (len(existing) != 1 or clean(existing[0][0].splitlines()[0]) != '.method private static ' + HELPER
                or not re.search(r'(?m)^\s*\.locals 6\s*$', existing[0][0])
                or Graph(existing[0][0]).canonical() != Graph(helper(owner)).canonical()):
            raise Unsupported("Conflicting or partial Mimd name-node helper")
        calls = validate_calls(graph, owner, HELPER, 6)
        for index, path in calls:
            if code[index + 1] != f"move-result {path}" or not code[index + 2].startswith(f"if-nez {path}, ") or code[index + 3] != "return-void" or graph.target(code[index + 2]) != index + 4:
                raise Unsupported("Name write failure no longer safely exits initialization")
            require_dead_result(graph, index + 4, path)
        if sum(call_parts(item, owner, writer_sig) is not None for item in code) != 1:
            raise Unsupported("Unexpected original writer calls after patch")
        # The third write is the mapped legacy branch. It must precede its
        # app-index get and policy call, so failure cannot register the app.
        between = code[calls[2][0] + 4:calls[3][0]]
        if not any("Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;" in item for item in between):
            raise Unsupported("Legacy name gate is no longer before app registration")
        retry = calls[3][0]
        uid_load = re.fullmatch(r'iget (v\d+), (v\d+), ' + re.escape(uid_field), code[retry + 8])
        if (not uid_load or not code[retry + 9].startswith(f'if-ne {uid_load[1]}, p1, ')
                or graph.target(code[retry + 9]) != calls[2][0] + 4):
            raise Unsupported('Existing mapped directory no longer retries missing UID registration')
        mapped_feature = retry - 12
        first_feature = re.fullmatch(r'sget-boolean (v\d+), ' + re.escape(owner) + r'->([^:]+):Z', code[mapped_feature])
        second_feature = re.fullmatch(r'sget-boolean ' + (first_feature[1] if first_feature else 'INVALID') + r', ' + re.escape(owner) + r'->([^:]+):Z', code[mapped_feature + 2])
        if (not first_feature or not second_feature or not code[mapped_feature + 1].startswith(f'if-nez {first_feature[1]}, ')
                or not code[mapped_feature + 3].startswith(f'if-eqz {first_feature[1]}, ')
                or graph.target(code[mapped_feature + 1]) != retry - 8
                or graph.target(code[mapped_feature + 3]) != graph.target(code[retry + 10])):
            raise Unsupported('Existing mapped directory feature gate changed')
        if code[mapped_feature - 1].split()[:1] != ['const/4'] or code[calls[5][0] - 9].split()[:1] != ['const/4']:
            raise Unsupported('Existing directory is no longer gated before cgroup.procs')
        return source, "already_applied", {"owner": owner, "method": method_signature(app[0]), "name_writes": 6,
                                           'uid_field': uid_field, 'existing_directory_name_gate': True}
    if "op13WriteMctrlName" in source:
        raise Unsupported("Partial Mimd node patch")
    calls = validate_calls(graph, owner, writer_sig, 4)
    if sum(call_parts(item, owner, writer_sig) is not None for item in code) != 5:
        raise Unsupported("Unknown other write call count")
    # All package writes share the one checked suffix register. Match the
    # StringBuilder data flow instead of relying on source method/class names.
    suffix_instruction = next(item for item in code if SUFFIX in item)
    suffix_reg = re.fullmatch(r'const-string(?:/jumbo)? (v\d+), "/memory.mctrl.name"', suffix_instruction)
    if not suffix_reg:
        raise Unsupported("Unknown name suffix register")
    for index, path in calls:
        append = re.fullmatch(r"invoke-virtual \{(v\d+), " + suffix_reg[1] + r"\}, Ljava/lang/StringBuilder;->append\(Ljava/lang/String;\)Ljava/lang/StringBuilder;", code[index - 4])
        if not append:
            raise Unsupported("Package write does not consume the checked suffix")
    # Identify the legacy UfsSwap || UniReclaim gate around the third write.
    third, third_path = calls[2]
    start = third - 12
    if start < 0 or not code[start].startswith("sget-boolean "):
        raise Unsupported("Unknown legacy feature gate start")
    feature = re.fullmatch(r"sget-boolean (v\d+), " + re.escape(owner) + r"->([^:]+):Z", code[start])
    other = re.fullmatch(r"sget-boolean " + (feature[1] if feature else "INVALID") + r", " + re.escape(owner) + r"->([^:]+):Z", code[start + 2])
    if not feature or not other or not code[start + 1].startswith(f"if-nez {feature[1]}, ") or not code[start + 3].startswith(f"if-eqz {feature[1]}, "):
        raise Unsupported("Unknown legacy feature condition")
    if graph.target(code[start + 1]) != start + 4 or graph.target(code[start + 3]) != third + 1:
        raise Unsupported("Unknown legacy feature branch targets")
    if not code[third + 1].startswith("goto "):
        raise Unsupported("Unknown legacy write continuation")
    # The first Map.get precedes the policy and swap calls and is reached only
    # after a successful create result. This is the safe insertion point.
    maps = [i for i, item in enumerate(code[:start]) if "Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;" in item]
    if len(maps) != 1:
        raise Unsupported("Unknown legacy app-map access")
    map_get = maps[0]
    insertion = map_get - 1
    if not code[insertion].startswith("iget-object ") or not code[insertion - 1].startswith("if-eqz "):
        raise Unsupported("Unknown legacy create success gate")
    create = code[insertion - 3]
    create_match = re.fullmatch(r"invoke-direct \{p0, (v\d+)\}, " + re.escape(owner) + r"->[^ (]+\(Ljava/lang/String;\)Z", create)
    if not create_match or not code[insertion - 2].startswith("move-result "):
        raise Unsupported("Unknown cgroup creation result flow")
    if graph.target(code[insertion - 1]) <= third:
        raise Unsupported("Failed cgroup create unexpectedly enters name initialization")
    # Feature identity is tied to earlier v2 UfsSwap and UniReclaim conditions.
    first, second = calls[0][0], calls[1][0]
    if sum("->" + feature[2] + ":Z" in item for item in code[:first]) != 1 or sum("->" + other[1] + ":Z" in item for item in code[first:second]) != 1:
        raise Unsupported("Feature gate differs from checked v2 branches")
    before = app[0]
    block_start = graph.nodes[start][1]
    block_end = graph.nodes[third + 1][1]  # includes old feature-skip label
    block = before[block_start:block_end]
    # Guard uses the dead path-result register; the following instructions do
    # not consume its old String value. Four call sites have this property.
    edits = []
    for ordinal, (index, path) in enumerate(calls):
        original = graph.nodes[index]
        next_label = f":op13_mctrl_ok_{ordinal}"
        replacement = (f"    invoke-static {{{path}, p3}}, {owner}->{HELPER}\n"
                       f"    move-result {path}\n    if-nez {path}, {next_label}\n"
                       f"    return-void\n    {next_label}\n")
        if index == third:
            local_start, local_end = original[1] - block_start, original[2] - block_start
            block = block[:local_start] + replacement + block[local_end:]
        else:
            edits.append((original[1], original[2], replacement))
    edits.extend([(block_start, block_end, ""), (graph.nodes[insertion][1], graph.nodes[insertion][1], block)])
    # Two legacy File.exists=true branches previously bypassed name after a
    # failed mkdir+name event. Recheck name on every existing targeted group.
    # For mapped groups, the current UID setter's actual field distinguishes a
    # fully registered group from the directory left by a previous name error.
    map_check = insertion - 6
    if not code[map_check].startswith('invoke-direct ') or not code[map_check + 2].startswith('if-nez '):
        raise Unsupported('Unknown mapped directory exists branch')
    mapped_exists = graph.target(code[map_check + 2])
    reclaim_call = calls[3][0]
    reclaim_check = reclaim_call - 13
    if not code[reclaim_check].startswith('invoke-direct ') or not code[reclaim_check + 2].startswith('if-nez '):
        raise Unsupported('Unknown UniReclaim directory exists branch')
    reclaim_exists = graph.target(code[reclaim_check + 2])
    if code[mapped_exists] != code[reclaim_exists] or not re.fullmatch(r'const/4 (v\d+), 0x1', code[mapped_exists]):
        raise Unsupported('Unknown existing-directory createdMemcg state')
    if not code[mapped_exists + 1].startswith('goto ') or code[reclaim_exists + 1].startswith('goto '):
        raise Unsupported('Unknown existing-directory continuation')
    # The mapped Map.get/UID setter registers are dead in its old exists branch.
    map_register = re.fullmatch(r'iget-object (v\d+), p0, (' + re.escape(owner) + r'->[^:]+:Ljava/util/Map;)', code[insertion])
    index_register = re.fullmatch(r'iget (v\d+), ' + (map_register[1] if map_register else 'INVALID') + r', (L[^;]+;->[^:]+:I)', code[insertion + 4])
    if not map_register or not index_register or uid_field.split('->')[0] != index_register[2].split('->')[0]:
        raise Unsupported('Current UID evidence differs from the mapped AppMsg class')
    continue_label = code[mapped_exists + 1].split()[-1]
    def existing_gate(path_register, result_register, ordinal):
        return (f'    new-instance {path_register}, Ljava/lang/StringBuilder;\n'
                f'    invoke-direct {{{path_register}}}, Ljava/lang/StringBuilder;-><init>()V\n'
                f'    invoke-virtual {{{path_register}, {create_match[1]}}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n'
                f'    move-result-object {path_register}\n'
                f'    invoke-virtual {{{path_register}, {suffix_reg[1]}}}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n'
                f'    move-result-object {path_register}\n'
                f'    invoke-virtual {{{path_register}}}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n'
                f'    move-result-object {path_register}\n'
                f'    invoke-static {{{path_register}, p3}}, {owner}->{HELPER}\n'
                f'    move-result {result_register}\n    if-nez {result_register}, :op13_mctrl_ok_{ordinal}\n'
                f'    return-void\n    :op13_mctrl_ok_{ordinal}\n')
    # Use the same register for the new boolean, with the same lifetime proof.
    path_register = map_register[1]
    mapped_gate = (f'    sget-boolean {path_register}, {owner}->{feature[2]}:Z\n'
                   f'    if-nez {path_register}, :op13_existing_name_required\n'
                   f'    sget-boolean {path_register}, {owner}->{other[1]}:Z\n'
                   f'    if-eqz {path_register}, {continue_label}\n'
                   '    :op13_existing_name_required\n')
    mapped_gate += existing_gate(path_register, path_register, 4)
    mapped_gate += ('    ' + code[insertion] + '\n    ' + code[insertion + 1] + '\n    ' + code[insertion + 2] + '\n    ' + code[insertion + 3] + '\n'
                   f'    iget {index_register[1]}, {path_register}, {uid_field}\n'
                   f'    if-ne {index_register[1]}, p1, :op13_mctrl_ok_2\n'
                   f'    goto {continue_label}\n')
    mapped_insert = graph.nodes[mapped_exists + 1][1]
    edits.append((mapped_insert, graph.nodes[mapped_exists + 1][2], mapped_gate))
    reclaim_register = calls[3][1]
    reclaim_insert = graph.nodes[reclaim_exists][2]
    edits.append((reclaim_insert, reclaim_insert, existing_gate(reclaim_register, reclaim_register, 5)))
    changed_method = before
    for start_offset, end_offset, value in sorted(edits, reverse=True):
        changed_method = changed_method[:start_offset] + value + changed_method[end_offset:]
    result = source[:app[1]] + changed_method + source[app[2]:]
    result = result.rstrip() + "\n\n" + helper(owner) + "\n"
    # The same structural verifier handles the first patch and future reruns.
    verified, state, _ = transform(result, uid_field)
    if state != "already_applied" or verified != result:
        raise Unsupported("Generated patch failed its semantic contract")
    return result, "applied", {"owner": owner, "method": method_signature(app[0]), "name_writes": 6,
                               "legacy_name_gate_moved_before_registration": True,
                               'uid_field': uid_field, 'existing_directory_name_gate': True}


def run(decoded, record, changed_entries):
    decoded, record, changed_entries = map(Path, (decoded, record, changed_entries))
    safe_path(decoded, decoded)
    safe_path(changed_entries, changed_entries.parent)
    if not decoded.is_dir():
        raise Unsupported("Current decoded directory missing")
    smali_dirs = []
    for directory in sorted(decoded.glob("smali*")):
        if not directory.is_dir() or directory.is_symlink():
            raise Unsupported("Unsafe DEX source directory")
        smali_dirs.append(directory)
    candidates = []
    runtime_root = os.environ.get("OP13_RUNTIME_ROOT")
    rg = None
    if runtime_root:
        cand = Path(runtime_root) / "tools" / "bin" / ("rg.exe" if os.name == "nt" else "rg")
        if cand.is_file():
            rg = str(cand)
    if rg is None:
        rg = shutil.which("rg")
    used_rg = False
    if rg and smali_dirs:
        proc = subprocess.run(
            [rg, "-l", "--fixed-strings", "--no-ignore", "--hidden", "-g", "*.smali",
             "-e", SUFFIX, "-e", "op13WriteMctrlName", "--", *(str(d) for d in smali_dirs)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode in (0, 1):
            used_rg = True
            for raw_line in sorted(line for line in proc.stdout.splitlines() if line):
                path = Path(raw_line)
                safe_path(path, decoded)
                source = path.read_text(encoding="utf-8")
                if SUFFIX in source or "op13WriteMctrlName" in source:
                    candidates.append((path, source, path.relative_to(decoded).parts[0]))
    if not used_rg and smali_dirs:
        suffix_b = SUFFIX.encode("utf-8")
        helper_b = b"op13WriteMctrlName"
        for directory in smali_dirs:
            stack = [str(directory)]
            while stack:
                current = stack.pop()
                sub_dirs = []
                for entry in os.scandir(current):
                    if entry.is_symlink():
                        raise Unsupported("Symlink is not an independent build path: " + entry.path)
                    if entry.is_dir(follow_symlinks=False):
                        sub_dirs.append(entry.path)
                    elif entry.name.endswith(".smali") and entry.is_file(follow_symlinks=False):
                        with open(entry.path, "rb") as stream:
                            raw = stream.read()
                        if suffix_b in raw or helper_b in raw:
                            path = Path(entry.path)
                            safe_path(path, decoded)
                            candidates.append((path, raw.decode("utf-8"), directory.name))
                sub_dirs.sort(reverse=True)
                stack.extend(sub_dirs)
        candidates.sort(key=lambda item: item[0])
    if len(candidates) != 1:
        raise Unsupported(f"Current JAR has missing/multiple Mimd name-node candidates: {len(candidates)}; require one; no decoded writes")
    previous = changed_entries.read_text(encoding="utf-8").splitlines() if changed_entries.exists() else []
    if any(not re.fullmatch(r"classes(?:[2-9]|[1-9]\d+)?\.dex", item) for item in previous):
        raise Unsupported("Invalid accumulated DEX entry list")
    report = {"state": "missing_target", "changed_entries": [], "cumulative_changed_entries": previous,
              "freeze_backend_restored": False, "device_tested": False}
    planned = None
    if candidates:
        path, source, directory = candidates[0]
        sibling_class, _ = uid_setter(source)
        sibling_paths = [file for tree in decoded.glob('smali*') for file in tree.glob(sibling_class[1:-1] + '.smali')]
        if len(sibling_paths) != 1:
            raise Unsupported('Current AppMsg evidence absent or ambiguous')
        safe_path(sibling_paths[0], decoded)
        uid_field = app_uid_field(source, sibling_paths[0].read_text(encoding='utf-8'))
        result, state, details = transform(source, uid_field)
        dex = "classes.dex" if directory == "smali" else directory.removeprefix("smali_") + ".dex"
        if not re.fullmatch(r"classes(?:[2-9]|[1-9]\d+)?\.dex", dex):
            raise Unsupported("Unknown DEX source directory: " + directory)
        report.update(state=state, source_class=str(path), target_dex=dex, **details)
        if state == "applied":
            report["changed_entries"] = [dex]
            report["cumulative_changed_entries"] = list(dict.fromkeys(previous + [dex]))
            planned = path, result, "".join(difflib.unified_diff(source.splitlines(keepends=True), result.splitlines(keepends=True), fromfile=str(path), tofile=str(path)))
    safe_path(record, record.parent)
    record.mkdir(parents=True, exist_ok=True)
    if planned:
        path, result, delta = planned
        atomic_write(path, result)
        atomic_write(changed_entries, "\n".join(report["cumulative_changed_entries"]) + "\n")
        atomic_write(record / "mimd-node.patch", delta)
    atomic_write(record / "mimd-node.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("decoded", type=Path)
    parser.add_argument("record", type=Path)
    parser.add_argument("changed_entries", type=Path)
    args = parser.parse_args()
    report = run(args.decoded, args.record, args.changed_entries)
    print(json.dumps(report, ensure_ascii=False))
    if report["state"] == "missing_target":
        print("Mimd: memory.mctrl.name target absent; skipping only this repair", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (OSError, UnicodeError, ValueError) as error:
        print("Mimd: " + str(error), file=sys.stderr)
        raise SystemExit(1)
