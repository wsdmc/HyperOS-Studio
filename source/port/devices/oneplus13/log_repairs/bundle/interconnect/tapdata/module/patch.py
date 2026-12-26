"""Resolve MiShare virtual Wi-Fi identities only when asking for an app icon."""
from pathlib import Path
import argparse
import difflib
import json
import re
import sys

OWNER = "Lcom/miui/mishare/tap/TapData;"
SEND = "Lcom/miui/mishare/tap/TapSendData;"
ICON = "Landroid/content/pm/PackageManager;->getApplicationIcon(Ljava/lang/String;)Landroid/graphics/drawable/Drawable;"
HELPER_NAME = "resolveVirtualTapIcon(Landroid/content/pm/PackageManager;Ljava/lang/String;)Landroid/graphics/drawable/Drawable;"
HELPER_REF = OWNER + "->" + HELPER_NAME
VIRTUAL_IDS = ("com.android.settings.wifi.list", "com.android.settings.wifi.dialog")
SETTINGS_PACKAGE = "com.android.settings"
EQUALS = "Ljava/lang/String;->equals(Ljava/lang/Object;)Z"
METHOD = re.compile(r"^\.method[^\n]*\n.*?^\.end method[^\n]*", re.M | re.S)
HELPER = '''.method private static resolveVirtualTapIcon(Landroid/content/pm/PackageManager;Ljava/lang/String;)Landroid/graphics/drawable/Drawable;
    .locals 1

    const-string v0, "com.android.settings.wifi.list"
    invoke-virtual {v0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-nez v0, :settings_icon

    const-string v0, "com.android.settings.wifi.dialog"
    invoke-virtual {v0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :query_icon

    :settings_icon
    const-string p1, "com.android.settings"

    :query_icon
    invoke-virtual {p0, p1}, Landroid/content/pm/PackageManager;->getApplicationIcon(Ljava/lang/String;)Landroid/graphics/drawable/Drawable;
    move-result-object v0
    return-object v0
.end method'''


def one(items, label):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f"{label}: expected 1, got {len(items)}")
    return items[0]


def icon_helper_program(body):
    """Parse a bounded, side-effect-free helper; register names are physical slots."""
    lines = [line.strip() for line in body.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    header = lines.pop(0).split()
    if (header[0] != ".method" or header[-1] != HELPER_NAME or
            sorted(header[1:-1]) != ["private", "static"] or lines.pop() != ".end method"):
        raise ValueError("Invalid icon helper declaration")
    layouts = [re.fullmatch(r"\.(locals|registers) ([0-9]+)", line) for line in lines]
    layout = one((match for match in layouts if match), "helper register layout")
    total = int(layout[2]) + (2 if layout[1] == "locals" else 0)
    if not 2 <= total <= 65535:
        raise ValueError("Invalid icon helper register count")
    parameter_start = total - 2

    def register(name):
        match = re.fullmatch(r"([vp])([0-9]+)", name.strip())
        if not match:
            raise ValueError("Invalid icon helper register: " + name)
        index = int(match[2])
        if match[1] == "p":
            if index >= 2:
                raise ValueError("Invalid icon helper parameter: " + name)
            index += parameter_start
        if index >= total:
            raise ValueError("Icon helper register outside declared layout: " + name)
        return index

    instructions, labels = [], {}
    for line in lines:
        line = re.sub(r"\s+#.*$", "", line)
        if re.fullmatch(r"\.(?:locals|registers) [0-9]+|\.line [0-9]+|\.(?:prologue|epilogue)", line):
            continue
        if re.fullmatch(r":[A-Za-z0-9_$]+", line):
            if line in labels:
                raise ValueError("Duplicate icon helper label: " + line)
            labels[line] = len(instructions)
            continue
        if match := re.fullmatch(r'const-string(?:/jumbo)? ([vp][0-9]+), "([^"\\]*)"', line):
            if match[2] not in (*VIRTUAL_IDS, SETTINGS_PACKAGE):
                raise ValueError("Unknown icon helper string: " + match[2])
            instruction = ("const", register(match[1]), match[2])
        elif match := re.fullmatch(r"invoke-virtual(/range)? \{([^}]+)\}, (.+)", line):
            if match[3] not in (EQUALS, ICON):
                raise ValueError("Unknown icon helper call: " + match[3])
            if match[1]:
                endpoints = match[2].split(" .. ")
                if len(endpoints) != 2:
                    raise ValueError("Invalid icon helper invoke range")
                start, end = map(register, endpoints)
                args = tuple(range(start, end + 1))
            else:
                args = tuple(register(name) for name in match[2].split(","))
            if len(args) != 2:
                raise ValueError("Icon helper call requires exactly two arguments")
            instruction = ("invoke", args, match[3])
        elif match := re.fullmatch(r"move-result(-object)? ([vp][0-9]+)", line):
            instruction = ("result", register(match[2]), "object" if match[1] else "boolean")
        elif match := re.fullmatch(r"move-object(?:/from16|/16)? ([vp][0-9]+), ([vp][0-9]+)", line):
            instruction = ("move", register(match[1]), register(match[2]))
        elif match := re.fullmatch(r"if-(eqz|nez) ([vp][0-9]+), (:[A-Za-z0-9_$]+)", line):
            instruction = ("if", register(match[2]), match[3], match[1] == "nez")
        elif match := re.fullmatch(r"goto(?:/16|/32)? (:[A-Za-z0-9_$]+)", line):
            instruction = ("goto", match[1])
        elif match := re.fullmatch(r"return-object ([vp][0-9]+)", line):
            instruction = ("return", register(match[1]))
        elif line == "nop":
            instruction = ("nop",)
        else:
            # In particular, a catch/throw or any unrecognized unreachable code is unsafe.
            raise ValueError("Unknown icon helper instruction/directive: " + line)
        instructions.append(instruction)
    if not instructions or len(instructions) > 128:
        raise ValueError("Invalid icon helper instruction count")
    if sum(instruction[0] == "invoke" and instruction[2] == ICON for instruction in instructions) != 1:
        raise ValueError("Icon helper must contain exactly one PackageManager lookup")
    for instruction in instructions:
        target = instruction[2] if instruction[0] == "if" else instruction[1] if instruction[0] == "goto" else None
        if target is not None and (target not in labels or labels[target] >= len(instructions)):
            raise ValueError("Invalid icon helper branch target: " + target)
    return instructions, labels, parameter_start


def execute_icon_helper(program, manager, identifier, drawable, calls, failure=None):
    """Interpret all equality domains while enforcing original receiver/result flow."""
    instructions, labels, parameter_start = program
    values = {parameter_start: manager, parameter_start + 1: identifier}
    pending = None
    pc = 0
    for _ in range(256):
        if not 0 <= pc < len(instructions):
            raise ValueError("Icon helper falls outside its control flow")
        instruction = instructions[pc]
        pc += 1
        op = instruction[0]
        if pending is not None and op != "result":
            raise ValueError("Icon helper call result is not consumed immediately")
        if op == "const":
            values[instruction[1]] = instruction[2]
        elif op == "move":
            value = values[instruction[2]]
            if isinstance(value, bool):
                raise ValueError("Icon helper moves a boolean as an object")
            values[instruction[1]] = value
        elif op == "invoke":
            receiver, argument = (values[slot] for slot in instruction[1])
            if instruction[2] == EQUALS:
                if not isinstance(receiver, str):
                    raise ValueError("Icon helper equality receiver is not a nonnull string")
                pending = ("boolean", isinstance(argument, str) and receiver == argument)
            else:
                if receiver is not manager:
                    raise ValueError("Icon helper changed the original PackageManager receiver")
                calls.append(argument)
                if failure is not None:
                    raise failure
                pending = ("object", drawable)
        elif op == "result":
            if pending is None or pending[0] != instruction[2]:
                raise ValueError("Invalid icon helper call result type")
            values[instruction[1]] = pending[1]
            pending = None
        elif op == "if":
            value = values[instruction[1]]
            if not isinstance(value, bool):
                raise ValueError("Icon helper branch does not use an equality result")
            if value == instruction[3]:
                pc = labels[instruction[2]]
        elif op == "goto":
            pc = labels[instruction[1]]
        elif op == "return":
            return values[instruction[1]]
    raise ValueError("Icon helper does not terminate")


def validate_icon_helper(body):
    """Prove both virtual mappings and the whole other-ID domain, not text identity.

    Only the three exact literals may occur and only String.equals may inspect an
    identifier. An opaque other identifier therefore covers every other value;
    Settings and null separately verify the remaining equality/null domains.
    No exception handler or additional side effect is accepted in the helper.
    """
    try:
        program = icon_helper_program(body)
        manager, drawable, other = object(), object(), object()
        for identifier in (*VIRTUAL_IDS, SETTINGS_PACKAGE, other, None):
            expected = SETTINGS_PACKAGE if identifier in VIRTUAL_IDS else identifier
            calls = []
            if execute_icon_helper(program, manager, identifier, drawable, calls) is not drawable:
                raise ValueError("Icon helper does not return the original Drawable")
            if len(calls) != 1 or calls[0] != expected:
                raise ValueError("Icon helper changed the package lookup for an identifier")
            failure = LookupError("original PackageManager failure")
            calls = []
            try:
                execute_icon_helper(program, manager, identifier, drawable, calls, failure)
            except LookupError as caught:
                if caught is not failure or len(calls) != 1 or calls[0] != expected:
                    raise ValueError("Icon helper changed the original exception path")
            else:
                raise ValueError("Icon helper swallowed the original lookup exception")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError("Existing icon helper has unknown semantics: " + str(exc)) from exc


def locate(decoded, descriptor):
    files = list(Path(decoded).glob("smali*/" + descriptor[1:-1] + ".smali"))
    path = one(files, descriptor)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Unsafe/non-file class: " + str(path))
    text = path.read_text(encoding="utf-8")
    if not re.search(r"^\.class[^\n]* " + re.escape(descriptor) + r"$", text, re.M):
        raise ValueError("Class descriptor/path mismatch")
    return path, text


def classify_virtual_identity(body, identifier):
    """Validate the existing string classifier's actual branches, fail on unknown code."""
    lines = [line.strip() for line in body.splitlines() if line.strip() and
             not line.lstrip().startswith((".", "#"))]
    labels = {line: index for index, line in enumerate(lines) if line.startswith(":")}
    registers = {"p0": identifier}
    result = None
    pc = 0
    for _ in range(200):
        line = lines[pc]
        pc += 1
        if line.startswith(":"):
            continue
        if match := re.fullmatch(r'const-string(?:/jumbo)? (\w+), "(.*)"', line):
            registers[match[1]] = match[2]
        elif match := re.fullmatch(r"invoke-virtual \{(\w+), (\w+)\}, Ljava/lang/String;->equals\(Ljava/lang/Object;\)Z", line):
            result = registers[match[1]] == registers[match[2]]
        elif match := re.fullmatch(r"move-result (\w+)", line):
            registers[match[1]] = result
        elif match := re.fullmatch(r"if-(eqz|nez) (\w+), (:\w+)", line):
            if bool(registers[match[2]]) == (match[1] == "nez"):
                pc = labels[match[3]]
        elif match := re.fullmatch(r"goto(?:/16|/32)? (:\w+)", line):
            pc = labels[match[1]]
        elif match := re.fullmatch(r"return-object (\w+)", line):
            return registers[match[1]]
        else:
            raise ValueError("Unknown virtual identity classifier instruction: " + line)
    raise ValueError("Virtual identity classifier did not terminate")


def validate_initializer(body, patched):
    """Verify incoming Context/identity, Drawable store and original catch flow."""
    pm_call = "Landroid/content/Context;->getPackageManager()Landroid/content/pm/PackageManager;"
    log_call = "Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I"
    lookup = HELPER_REF if patched else ICON
    lines = [line.strip() for line in body.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    header = lines.pop(0).split()
    if (header[:2] != [".method", "private"] or len(header) != 3 or
            not header[2].endswith("(Landroid/content/Context;Ljava/lang/String;)V") or
            lines.pop() != ".end method"):
        raise ValueError("Unknown icon initializer declaration")
    layout = one((match for line in lines if (match := re.fullmatch(r"\.(locals|registers) ([0-9]+)", line))), "initializer register layout")
    total = int(layout[2]) + (3 if layout[1] == "locals" else 0)
    if not 3 <= total <= 65535:
        raise ValueError("Invalid icon initializer register count")
    start = total - 3

    def slot(name):
        match = re.fullmatch(r"([vp])([0-9]+)", name.strip())
        if not match:
            raise ValueError("Invalid initializer register: " + name)
        index = int(match[2])
        if match[1] == "p":
            if index >= 3:
                raise ValueError("Invalid initializer parameter")
            index += start
        if index >= total:
            raise ValueError("Initializer register outside declared layout")
        return index

    instructions, labels, catches = [], {}, []
    for line in lines:
        line = re.sub(r"\s+#.*$", "", line)
        if re.fullmatch(r"\.(?:locals|registers) [0-9]+|\.line [0-9]+|\.(?:prologue|epilogue)", line):
            continue
        if re.fullmatch(r":[A-Za-z0-9_$]+", line):
            if line in labels:
                raise ValueError("Duplicate initializer label")
            labels[line] = len(instructions)
            continue
        if match := re.fullmatch(r"\.catch Landroid/content/pm/PackageManager\$NameNotFoundException; \{(:\S+) \.\. (:\S+)\} (:\S+)", line):
            catches.append(tuple(match.groups()))
            continue
        if match := re.fullmatch(r"invoke-(virtual|static)(/range)? \{([^}]+)\}, (.+)", line):
            if match[4] not in (pm_call, lookup, log_call):
                raise ValueError("Unknown initializer call: " + match[4])
            if match[2]:
                endpoints = match[3].split(" .. ")
                if len(endpoints) != 2:
                    raise ValueError("Invalid initializer invoke range")
                first, last = map(slot, endpoints)
                args = tuple(range(first, last + 1))
            else:
                args = tuple(slot(name) for name in match[3].split(","))
            expected_opcode = "static" if match[4] == log_call or (patched and match[4] == lookup) else "virtual"
            expected_count = 1 if match[4] == pm_call else 3 if match[4] == log_call else 2
            if match[1] != expected_opcode or len(args) != expected_count:
                raise ValueError("Initializer call opcode/arguments changed")
            instruction = ("invoke", args, match[4])
        elif match := re.fullmatch(r"move-result-object ([vp][0-9]+)", line):
            instruction = ("result", slot(match[1]))
        elif match := re.fullmatch(r"move-object(?:/from16|/16)? ([vp][0-9]+), ([vp][0-9]+)", line):
            instruction = ("move", slot(match[1]), slot(match[2]))
        elif match := re.fullmatch(r"move-exception ([vp][0-9]+)", line):
            instruction = ("exception", slot(match[1]))
        elif match := re.fullmatch(r'const-string(?:/jumbo)? ([vp][0-9]+), "([^"\\]*)"', line):
            instruction = ("const", slot(match[1]), match[2])
        elif match := re.fullmatch(r"const(?:/4|/16)? ([vp][0-9]+), 0x0", line):
            instruction = ("const", slot(match[1]), None)
        elif match := re.fullmatch(r"iput-object ([vp][0-9]+), ([vp][0-9]+), " + re.escape(OWNER) + r"->(\w+):Landroid/graphics/drawable/Drawable;", line):
            instruction = ("store", slot(match[1]), slot(match[2]), match[3])
        elif match := re.fullmatch(r"goto(?:/16|/32)? (:\S+)", line):
            instruction = ("goto", match[1])
        elif line == "return-void":
            instruction = ("return",)
        elif line == "nop":
            instruction = ("nop",)
        else:
            raise ValueError("Unknown initializer instruction/directive: " + line)
        instructions.append(instruction)
    if len(instructions) > 128:
        raise ValueError("Initializer exceeds supported control flow")
    catch = one(catches, "original NameNotFoundException catch")
    if any(label not in labels for label in catch):
        raise ValueError("Unknown initializer exception boundary")
    try_start, try_end, handler = (labels[label] for label in catch)
    if not 0 <= try_start < try_end <= len(instructions) or not 0 <= handler < len(instructions):
        raise ValueError("Invalid initializer exception boundary")
    for ref in (pm_call, lookup, log_call):
        one((instruction for instruction in instructions if instruction[0] == "invoke" and instruction[2] == ref), ref)
    store = one((instruction for instruction in instructions if instruction[0] == "store"), "original Drawable store")
    for index, instruction in enumerate(instructions):
        if instruction == store or (instruction[0] == "invoke" and instruction[2] in (pm_call, lookup)):
            if not try_start <= index < try_end:
                raise ValueError("Icon lookup/provenance outside original NameNotFoundException catch")
        if instruction[0] == "goto" and (instruction[1] not in labels or labels[instruction[1]] >= len(instructions)):
            raise ValueError("Invalid initializer branch")
    this, context, identity, manager, drawable, failure = (object() for _ in range(6))
    for fail in (False, True):
        values = {start: this, start + 1: context, start + 2: identity}
        pending, exception = None, None
        calls, stores, logs = [], [], []
        pc = 0
        for _ in range(256):
            if not 0 <= pc < len(instructions):
                raise ValueError("Initializer falls outside its control flow")
            instruction = instructions[pc]
            pc += 1
            op = instruction[0]
            if pending is not None and op != "result":
                raise ValueError("Initializer call result not consumed immediately")
            if exception is not None and op != "exception":
                raise ValueError("Initializer exception not consumed immediately")
            if op == "invoke":
                args = tuple(values[index] for index in instruction[1])
                if instruction[2] == pm_call:
                    if args != (context,):
                        raise ValueError("Initializer changed incoming Context")
                    calls.append(pm_call)
                    pending = manager
                elif instruction[2] == lookup:
                    if args != (manager, identity):
                        raise ValueError("Initializer changed original PackageManager/identity")
                    calls.append(lookup)
                    if fail:
                        exception, pc = failure, handler
                    else:
                        pending = drawable
                else:
                    if args != ("TapData", "get icon error", failure):
                        raise ValueError("Initializer changed original exception logging provenance")
                    logs.append(args)
            elif op == "result":
                if pending is None:
                    raise ValueError("Initializer move-result lacks original result")
                values[instruction[1]], pending = pending, None
            elif op == "exception":
                if exception is None:
                    raise ValueError("Initializer move-exception lacks original exception")
                values[instruction[1]], exception = exception, None
            elif op == "move":
                values[instruction[1]] = values[instruction[2]]
            elif op == "const":
                values[instruction[1]] = instruction[2]
            elif op == "store":
                if values[instruction[1]] is not drawable or values[instruction[2]] is not this:
                    raise ValueError("Initializer does not store original Drawable into original TapData")
                stores.append(instruction[3])
            elif op == "goto":
                pc = labels[instruction[1]]
            elif op == "return":
                if calls != [pm_call, lookup] or stores != ([] if fail else [store[3]]) or len(logs) != int(fail):
                    raise ValueError("Initializer changed original success/exception flow")
                break
        else:
            raise ValueError("Initializer does not terminate")
    return store[3]


def icon_role_program(body, parameter_count):
    """Parse only field accessors and the existing initializer's void callers."""
    lines = [line.strip() for line in body.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    header = lines.pop(0).split()
    if lines.pop() != ".end method" or "static" in header:
        raise ValueError("Unknown icon field role declaration")
    layout = one((match for line in lines if (match := re.fullmatch(r"\.(locals|registers) ([0-9]+)", line))), "icon role register layout")
    total = int(layout[2]) + (parameter_count if layout[1] == "locals" else 0)
    if not parameter_count <= total <= 65535:
        raise ValueError("Invalid icon field role register count")
    start = total - parameter_count

    def slot(name):
        match = re.fullmatch(r"([vp])([0-9]+)", name.strip())
        if not match:
            raise ValueError("Invalid icon field role register")
        index = int(match[2])
        if match[1] == "p":
            if index >= parameter_count:
                raise ValueError("Invalid icon field role parameter")
            index += start
        if index >= total:
            raise ValueError("Icon field role register outside declared layout")
        return index

    instructions, labels = [], {}
    for line in lines:
        line = re.sub(r"\s+#.*$", "", line)
        if re.fullmatch(r"\.(?:locals|registers) [0-9]+|\.line [0-9]+|\.(?:prologue|epilogue)", line):
            continue
        if re.fullmatch(r":[A-Za-z0-9_$]+", line):
            if line in labels:
                raise ValueError("Duplicate icon field role label")
            labels[line] = len(instructions)
            continue
        if match := re.fullmatch(r"(iget|iput)-object ([vp][0-9]+), ([vp][0-9]+), " + re.escape(OWNER) + r"->(\w+):(Landroid/graphics/drawable/Drawable;|Landroid/content/Context;|Ljava/lang/String;)", line):
            instruction = (match[1], slot(match[2]), slot(match[3]), match[4] + ":" + match[5])
        elif match := re.fullmatch(r"move-object(?:/from16|/16)? ([vp][0-9]+), ([vp][0-9]+)", line):
            instruction = ("move", slot(match[1]), slot(match[2]))
        elif match := re.fullmatch(r"const(?:/4|/16)? ([vp][0-9]+), 0x0", line):
            instruction = ("null", slot(match[1]))
        elif match := re.fullmatch(r"invoke-direct(/range)? \{([^}]+)\}, (.+)", line):
            if match[1]:
                endpoints = match[2].split(" .. ")
                if len(endpoints) != 2:
                    raise ValueError("Invalid icon field role invoke range")
                first, last = map(slot, endpoints)
                args = tuple(range(first, last + 1))
            else:
                args = tuple(slot(name) for name in match[2].split(","))
            instruction = ("invoke", args, match[3])
        elif match := re.fullmatch(r"if-(eqz|nez) ([vp][0-9]+), (:[A-Za-z0-9_$]+)", line):
            instruction = ("if", slot(match[2]), match[3], match[1] == "nez")
        elif match := re.fullmatch(r"goto(?:/16|/32)? (:[A-Za-z0-9_$]+)", line):
            instruction = ("goto", match[1])
        elif match := re.fullmatch(r"return-object ([vp][0-9]+)", line):
            instruction = ("return", slot(match[1]))
        elif line == "return-void":
            instruction = ("return",)
        elif line == "nop":
            instruction = ("nop",)
        else:
            raise ValueError("Unknown icon field role instruction/directive: " + line)
        instructions.append(instruction)
    if not instructions or len(instructions) > 64:
        raise ValueError("Invalid icon field role instruction count")
    for instruction in instructions:
        target = instruction[2] if instruction[0] == "if" else instruction[1] if instruction[0] == "goto" else None
        if target is not None and (target not in labels or labels[target] >= len(instructions)):
            raise ValueError("Invalid icon field role branch target")
    return instructions, labels, start


def execute_icon_role(program, parameters, fields):
    instructions, labels, start = program
    values = dict(enumerate(parameters, start))
    reads, stores, calls = [], [], []
    pc = 0
    for _ in range(128):
        if not 0 <= pc < len(instructions):
            raise ValueError("Icon field role falls outside its control flow")
        instruction = instructions[pc]
        pc += 1
        op = instruction[0]
        if op in ("iget", "iput"):
            if values[instruction[2]] is not parameters[0]:
                raise ValueError("Icon field role changed the original TapData receiver")
            if op == "iget":
                reads.append(instruction[3])
                values[instruction[1]] = fields[instruction[3]]
            else:
                stores.append((instruction[3], values[instruction[1]]))
                fields[instruction[3]] = values[instruction[1]]
        elif op == "move":
            values[instruction[1]] = values[instruction[2]]
        elif op == "null":
            values[instruction[1]] = None
        elif op == "invoke":
            calls.append((instruction[2], tuple(values[index] for index in instruction[1])))
        elif op == "if":
            if (values[instruction[1]] is not None) == instruction[3]:
                pc = labels[instruction[2]]
        elif op == "goto":
            pc = labels[instruction[1]]
        elif op == "return":
            return values[instruction[1]] if len(instruction) == 2 else None, reads, stores, calls
    raise ValueError("Icon field role does not terminate")


def validate_icon_field_roles(text, initializer_signature, stored_field):
    """Derive base/override roles from consumers, never an obfuscated field name."""
    methods = [match.group() for match in METHOD.finditer(text)]
    declarations = {}
    for declaration in re.findall(r"^\.field ([^\n]+)", text, re.M):
        parts = declaration.split()
        if "static" not in parts[:-1]:
            declarations.setdefault(parts[-1], []).append(parts[:-1])

    def declared(field):
        one(declarations.get(field, []), "icon role instance field " + field)

    drawable = "Landroid/graphics/drawable/Drawable;"
    getters = [body for body in methods if body.splitlines()[0].endswith("()" + drawable)]
    if len(getters) != 2:
        raise ValueError("Unknown/ambiguous Drawable consumer roles")
    programs, accessed = [], []
    for body in getters:
        if body.splitlines()[0].split()[1:-1] != ["public"]:
            raise ValueError("Unknown Drawable consumer declaration")
        program = icon_role_program(body, 1)
        if any(instruction[0] not in ("iget", "move", "null", "if", "goto", "return", "nop") or
               (instruction[0] == "return" and len(instruction) != 2) or
               (instruction[0] == "iget" and not instruction[3].endswith(":" + drawable))
               for instruction in program[0]):
            raise ValueError("Unknown Drawable consumer side effect/type")
        fields = {instruction[3] for instruction in program[0] if instruction[0] == "iget"}
        for field in fields:
            declared(field)
        programs.append(program)
        accessed.append(fields)
    direct = one((index for index, fields in enumerate(accessed) if len(fields) == 1), "direct base-icon consumer")
    base = one(accessed[direct], "base-icon field")
    override = one(accessed[1 - direct] - {base}, "override-icon field")
    if accessed[1 - direct] != {base, override}:
        raise ValueError("Unknown override/base icon relationship")
    this = object()
    for base_value in (None, object()):
        for override_value in (None, object()):
            fields = {base: base_value, override: override_value}
            for index, program in enumerate(programs):
                value, _, stores, calls = execute_icon_role(program, (this,), dict(fields))
                expected = base_value if index == direct or override_value is None else override_value
                if value is not expected or stores or calls:
                    raise ValueError("Drawable consumers changed the base/override result flow")
    if stored_field + ":" + drawable != base:
        raise ValueError("Initializer Drawable field differs from the actual base-icon consumer")

    initializer_ref = OWNER + "->" + initializer_signature
    constructor = one((body for body in methods if body.splitlines()[0].endswith(" <init>(Landroid/content/Context;Ljava/lang/String;)V")), "Context/identity constructor")
    if sorted(constructor.splitlines()[0].split()[1:-1]) != ["constructor", "public"]:
        raise ValueError("Unknown Context/identity constructor declaration")
    program = icon_role_program(constructor, 3)
    if any(instruction[0] not in ("iput", "move", "null", "invoke", "return", "nop") or
           (instruction[0] == "return" and len(instruction) != 1) for instruction in program[0]):
        raise ValueError("Unknown Context/identity constructor control flow")
    context, identity = object(), object()
    result, reads, stores, calls = execute_icon_role(program, (this, context, identity), {})
    identity_field = one((field for field, value in stores if value is identity and field.endswith(":Ljava/lang/String;")), "constructor incoming identity field")
    context_field = one((field for field, value in stores if value is context and field.endswith(":Landroid/content/Context;")), "constructor incoming Context field")
    for field in (identity_field, context_field):
        declared(field)
    if (result is not None or reads or len(stores) != 2 or
            calls != [("Ljava/lang/Object;-><init>()V", (this,)),
                      (initializer_ref, (this, context, identity))]):
        raise ValueError("Constructor changed original identity/Context initializer provenance")

    # The current identity refresh must use the same saved Context and identity field.
    refresh = one((body for body in methods if body != constructor and initializer_ref in body), "identity refresh initializer caller")
    header = refresh.splitlines()[0].split()
    if header[1:-1] != ["public"] or not header[-1].endswith("(Ljava/lang/String;)V"):
        raise ValueError("Unknown identity refresh declaration")
    program = icon_role_program(refresh, 2)
    if any(instruction[0] not in ("iget", "iput", "move", "null", "invoke", "return", "nop") or
           (instruction[0] == "return" and len(instruction) != 1) for instruction in program[0]):
        raise ValueError("Unknown identity refresh control flow")
    result, reads, stores, calls = execute_icon_role(program, (this, identity), {context_field: context})
    if (result is not None or reads != [context_field] or stores != [(identity_field, identity)] or
            calls != [(initializer_ref, (this, context, identity))]):
        raise ValueError("Identity refresh changed saved Context/identity initializer provenance")


def transform(text):
    methods = list(METHOD.finditer(text))
    helpers = [m for m in methods if m.group().splitlines()[0].endswith(" " + HELPER_NAME)]
    if helpers:
        validate_icon_helper(one(helpers, "helper").group())
    targets = [m for m in methods if m not in helpers and
               (ICON in m.group() or HELPER_REF in m.group()) and
               m.group().splitlines()[0].endswith("(Landroid/content/Context;Ljava/lang/String;)V")]
    method = one(targets, "TapData icon initializer")
    body = method.group()
    if not helpers and HELPER_REF in text:
        raise ValueError("Helper call exists without helper definition")
    if helpers and (body.count(HELPER_REF) != 1 or ICON in body or text.count(HELPER_REF) != 1):
        raise ValueError("Partial/ambiguous virtual icon patch")
    try:
        field = validate_initializer(body, bool(helpers))
        validate_icon_field_roles(text, body.splitlines()[0].split()[-1], field)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Unknown icon initializer provenance") from exc
    if helpers:
        return text, "already-patched", method.group().splitlines()[0]
    pattern = r"invoke-virtual(?P<range>/range)? (?P<args>\{[^\n]+\}), " + re.escape(ICON)
    call = one(re.finditer(pattern, body), "getApplicationIcon call")
    replacement = "invoke-static" + (call["range"] or "") + " " + call["args"] + ", " + HELPER_REF
    updated = body[:call.start()] + replacement + body[call.end():]
    return text[:method.start()] + updated + text[method.end():] + "\n\n" + HELPER + "\n", "patched", method.group().splitlines()[0]


def patch(decoded, record, session=None):
    decoded = Path(decoded)
    record = Path(record)
    if not decoded.is_dir():
        raise ValueError("Decoded input directory does not exist")
    path, text = locate(decoded, OWNER)
    send_path, send_text = locate(decoded, SEND)
    classifiers = [m.group() for m in METHOD.finditer(send_text)
                   if all(s in m.group() for s in ('"com.android.settings.wifi.list"',
                          '"com.android.settings.wifi.dialog"', '"wifi"'))
                   and m.group().splitlines()[0].endswith("(Ljava/lang/String;)Ljava/lang/String;")]
    classifier = one(classifiers, "existing Wi-Fi virtual identity classifier")
    for identifier in ("com.android.settings.wifi.list", "com.android.settings.wifi.dialog"):
        try:
            classification = classify_virtual_identity(classifier, identifier)
        except (KeyError, IndexError) as exc:
            raise ValueError("Unknown virtual identity classifier control flow") from exc
        if classification != "wifi":
            raise ValueError("Existing virtual identity classifier does not classify " + identifier + " as wifi")
    updated, state, signature = transform(text)
    root = path.relative_to(decoded).parts[0]
    if root == "smali":
        entry = "classes.dex"
    elif re.fullmatch(r"smali_classes(?:[2-9]|[1-9][0-9]+)", root):
        entry = root.removeprefix("smali_") + ".dex"
    else:
        raise ValueError("Unknown DEX directory: " + root)
    report = {"status": state, "class": OWNER, "method": signature,
              "changed_entry": entry if state == "patched" else None,
              "icon_package_for_virtual_wifi": "com.android.settings",
              "original_identity_and_callback_paths_preserved": True,
              "real_name_not_found_exception_path_preserved": True,
              "virtual_identity_classifier": str(send_path.relative_to(decoded)),
              "device_validated": False}
    record.mkdir(parents=True, exist_ok=True)
    if updated != text:
        diff = "".join(difflib.unified_diff(text.splitlines(True), updated.splitlines(True),
                    fromfile=str(path.relative_to(decoded)), tofile=str(path.relative_to(decoded))))
        (record / "tapdata.patch").write_text(diff, encoding="utf-8")
        path.write_text(updated, encoding="utf-8", newline="\n")
        if session:
            entries = Path(session) / "changed.entries"
            previous = entries.read_text().splitlines() if entries.exists() else []
            if entry not in previous:
                entries.write_text("\n".join(previous + [entry]) + "\n", encoding="utf-8")
    (record / "patch.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--decoded", type=Path)
    parser.add_argument("--session", type=Path)
    parser.add_argument("--record", type=Path, required=True)
    args = parser.parse_args()
    try:
        if bool(args.decoded) == bool(args.session):
            raise ValueError("Use exactly one of --decoded or --session")
        print(json.dumps(patch(args.decoded or args.session / "decoded", args.record, args.session)))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
