"""Exclude Tango ARM32 translation from the native-only multiArch requirement.

The caller supplies the current services.jar decode. No old DEX or method body is
copied. The two scratch registers are proven dead until their stock definitions.
"""
from pathlib import Path
import argparse
import json
import re


CLASS = "com/android/server/pm/PackageAbiHelperImpl.smali"
SIGNATURE = "getNativelySupportedAbis([Ljava/lang/String;)[Ljava/lang/String;"
BEGIN = "# op13-tango-native-abi-filter-v1-begin"
END = "# op13-tango-native-abi-filter-v1-end"
PROPERTY = "ro.vendor.mi_fake_32bit_support"
METHOD = re.compile(r"(?m)^\.method[^\n]*\n[\s\S]*?^\.end method[^\n]*(?:\n|$)")
REG = r"[vp]\d+"
LABEL = r":[A-Za-z0-9_$.-]+"


class PatchError(RuntimeError):
    pass


def one(values, description):
    values = list(values)
    if len(values) != 1:
        raise PatchError(f"{description}: expected one, got {len(values)}")
    return values[0]


def instructions(body):
    rows = []
    offset = 0
    for line in body.splitlines(keepends=True):
        code = line.strip()
        if code and not code.startswith((".", "#", ":")):
            rows.append((offset, code))
        offset += len(line)
    return rows


def match(code, pattern, description):
    result = re.fullmatch(pattern, code)
    if result is None:
        raise PatchError(f"Unsupported {description}: {code}")
    return result


def call(code, opcode, registers, target):
    escaped = r"\s*,\s*".join(re.escape(reg) for reg in registers)
    pattern = re.escape(opcode) + r"\s+\{\s*" + escaped + r"\s*\}\s*,\s*" + re.escape(target)
    match(code, pattern, target)


def result(code, opcode="move-result-object"):
    return match(code, re.escape(opcode) + rf"\s+({REG})", opcode)[1]


def physical(register, locals_count, total):
    value = int(register[1:]) + (locals_count if register[0] == "p" else 0)
    if value >= total:
        raise PatchError("Register is outside the declared method frame")
    return value


def inspect_stock(body):
    rows = instructions(body)
    candidates = [(i, row) for i, row in enumerate(rows)
                  if "Ldalvik/system/VMRuntime;->getInstructionSet(Ljava/lang/String;)Ljava/lang/String;" in row[1]]
    index, _ = one(candidates, "VMRuntime.getInstructionSet semantic anchor")
    if index + 16 >= len(rows):
        raise PatchError("Native ABI property filter is truncated")
    sequence = rows[index:index + 17]
    codes = [row[1] for row in sequence]
    abi = match(codes[0], rf"invoke-static\s+\{{\s*({REG})\s*\}}\s*,\s*"
                + re.escape("Ldalvik/system/VMRuntime;->getInstructionSet(Ljava/lang/String;)Ljava/lang/String;"),
                "getInstructionSet input")[1]
    isa = result(codes[1])
    builder = match(codes[2], rf"new-instance\s+({REG})\s*,\s*Ljava/lang/StringBuilder;", "StringBuilder definition")[1]
    call(codes[3], "invoke-direct", [builder], "Ljava/lang/StringBuilder;-><init>()V")
    prefix = match(codes[4], rf'const-string(?:/jumbo)?\s+({REG})\s*,\s*"ro\.dalvik\.vm\.isa\."', "ISA property prefix")[1]
    call(codes[5], "invoke-virtual", [builder, prefix], "Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;")
    if result(codes[6]) != builder:
        raise PatchError("Builder prefix append changes its destination")
    call(codes[7], "invoke-virtual", [builder, isa], "Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;")
    if result(codes[8]) != builder:
        raise PatchError("Builder ISA append changes its destination")
    call(codes[9], "invoke-virtual", [builder], "Ljava/lang/StringBuilder;->toString()Ljava/lang/String;")
    property_reg = result(codes[10])
    call(codes[11], "invoke-static", [property_reg], "Landroid/os/SystemProperties;->get(Ljava/lang/String;)Ljava/lang/String;")
    property_value = result(codes[12])
    call(codes[13], "invoke-static", [property_value], "Landroid/text/TextUtils;->isEmpty(Ljava/lang/CharSequence;)Z")
    empty = result(codes[14], "move-result")
    skip = match(codes[15], rf"if-eqz\s+{re.escape(empty)}\s*,\s*({LABEL})", "native ABI skip branch")[1]
    add = match(codes[16], rf"invoke-interface\s+\{{\s*({REG})\s*,\s*{re.escape(abi)}\s*\}}\s*,\s*"
                + re.escape("Ljava/util/List;->add(Ljava/lang/Object;)Z"), "native ABI add")[1]
    # The skip label must be immediately after add, ignoring only debug metadata.
    tail_start = sequence[16][0] + len(body[sequence[16][0]:].splitlines(keepends=True)[0])
    tail = []
    for line in body[tail_start:].splitlines():
        item = line.strip()
        if not item or item.startswith((".", "#")):
            continue
        tail.append(item)
        break
    if tail != [skip]:
        raise PatchError("Native ABI skip does not join directly after List.add")
    one(re.finditer(rf"(?m)^\s*{re.escape(skip)}\s*$", body), "native ABI skip label definition")
    declaration = one(re.finditer(r"(?m)^\s*\.(locals|registers)\s+(\d+)\s*(?:#[^\n]*)?$", body), "register declaration")
    if " static " not in body.splitlines()[0] or SIGNATURE not in body.splitlines()[0]:
        raise PatchError("Unsupported native ABI method signature or instance method")
    count = int(declaration[2])
    locals_count = count if declaration[1] == "locals" else count - 1
    total = locals_count + 1
    if locals_count < 0:
        raise PatchError("Invalid native ABI register declaration")
    values = [physical(reg, locals_count, total) for reg in (builder, prefix, isa, abi, add)]
    if len(set(values)) != len(values):
        raise PatchError("Scratch registers alias a live ABI, ISA or collection")
    if any(number > 15 for number in values[:3]):
        raise PatchError("Scratch or ISA registers require unsupported invoke encoding")
    # No branch label may enter in the middle of the stock property block.
    middle = body[sequence[2][0]:sequence[16][0]]
    if re.search(r"(?m)^\s*:", middle):
        raise PatchError("Native ABI property block has an additional branch entry")
    return {"offset": sequence[2][0], "builder": builder, "prefix": prefix,
            "isa": isa, "abi": abi, "skip": skip, "list": add}


def block(context, label, newline):
    builder, prefix, isa, skip = (context[key] for key in ("builder", "prefix", "isa", "skip"))
    lines = [
        "    " + BEGIN,
        f'    const-string/jumbo {builder}, "arm"',
        f"    invoke-virtual {{{builder}, {isa}}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
        f"    move-result {builder}",
        f"    if-eqz {builder}, {label}",
        f'    const-string/jumbo {builder}, "{PROPERTY}"',
        f"    const/4 {prefix}, 0x0",
        f"    invoke-static {{{builder}, {prefix}}}, Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z",
        f"    move-result {builder}",
        f"    if-nez {builder}, {skip}",
        "    " + label,
        "    " + END,
    ]
    return newline.join(lines) + newline


def inspect_injection(body):
    """Recognize the compiled instruction semantics; comments are optional.

    Baksmali drops comments and regenerates branch labels. The payload must still
    match all nine instructions and reconnect to the current stock ABI filter.
    """
    count_begin, count_end = body.count(BEGIN), body.count(END)
    if (count_begin, count_end) not in {(0, 0), (1, 1)}:
        raise PatchError("Partial or duplicate native ABI injection markers")
    rows = instructions(body)
    index, _ = one(((i, row) for i, row in enumerate(rows)
                    if "Ldalvik/system/VMRuntime;->getInstructionSet(Ljava/lang/String;)Ljava/lang/String;" in row[1]),
                   "VMRuntime.getInstructionSet semantic anchor")
    if index + 2 >= len(rows):
        raise PatchError("Native ABI method is truncated")
    first = rows[index + 2][1]
    if first.startswith("new-instance") and not count_begin:
        return None
    if index + 11 >= len(rows):
        raise PatchError("Native ABI injection is truncated")
    isa = result(rows[index + 1][1])
    injected = rows[index + 2:index + 11]
    codes = [row[1] for row in injected]
    builder = match(codes[0], rf'const-string(?:/jumbo)?\s+({REG})\s*,\s*"arm"', "translation ISA discriminator")[1]
    call(codes[1], "invoke-virtual", [builder, isa], "Ljava/lang/String;->equals(Ljava/lang/Object;)Z")
    if result(codes[2], "move-result") != builder:
        raise PatchError("Translation discriminator result changes register")
    continuation = match(codes[3], rf"if-eqz\s+{re.escape(builder)}\s*,\s*({LABEL})", "translation continuation")[1]
    match(codes[4], rf'const-string(?:/jumbo)?\s+{re.escape(builder)}\s*,\s*"{re.escape(PROPERTY)}"', "Tango translation property")
    prefix = match(codes[5], rf"const/4\s+({REG})\s*,\s*(?:0x0|0)", "translation flag default false")[1]
    call(codes[6], "invoke-static", [builder, prefix], "Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z")
    if result(codes[7], "move-result") != builder:
        raise PatchError("Translation flag result changes register")
    skip = match(codes[8], rf"if-nez\s+{re.escape(builder)}\s*,\s*({LABEL})", "translated ABI skip")[1]
    stock_start = rows[index + 11][0]
    after_last = injected[-1][0] + len(body[injected[-1][0]:].splitlines(keepends=True)[0])
    middle = body[after_last:stock_start]
    if re.findall(r"(?m)^[ \t]*(:[A-Za-z0-9_$.-]+)[ \t]*\r?$", middle) != [continuation]:
        raise PatchError("Translation continuation does not lead directly to stock filter")
    start = injected[0][0]
    if count_begin:
        marker_start = body.rfind("\n", 0, body.index(BEGIN)) + 1
        prior_end = rows[index + 1][0] + len(body[rows[index + 1][0]:].splitlines(keepends=True)[0])
        if not prior_end <= marker_start <= start or not start < body.index(END) < stock_start:
            raise PatchError("Injection markers are outside the supported payload")
        start = marker_start
    stock = body[:start] + body[stock_start:]
    context = inspect_stock(stock)
    expected = {"builder": builder, "prefix": prefix, "isa": isa, "skip": skip}
    if any(context[key] != value for key, value in expected.items()) or context["offset"] != start:
        raise PatchError("Injection does not reconnect to the current native ABI filter")
    if re.search(re.escape(continuation) + r"(?![A-Za-z0-9_$.-])", stock):
        raise PatchError("Injection continuation is referenced outside the payload")
    return stock


def transform_method(body, rollback_only=False):
    newline = "\r\n" if "\r\n" in body else "\n"
    stock = inspect_injection(body)
    if stock is not None:
        return (stock, "removed") if rollback_only else (body, "already-patched")
    context = inspect_stock(body)
    if rollback_only:
        return body, "already-original"
    labels = set(re.findall(r"(?m)^\s*(:[A-Za-z0-9_$.-]+)\s*$", body))
    label = ":op13_tango_native_abi"
    index = 0
    while label in labels:
        index += 1
        label = f":op13_tango_native_abi_{index}"
    payload = block(context, label, newline)
    output = body[:context["offset"]] + payload + body[context["offset"]:]
    # Validate the exact injected state before any caller may write.
    verified, state = transform_method(output)
    if verified != output or state != "already-patched":
        raise PatchError("New native ABI injection failed exact state verification")
    return output, "applied"


def transform_text(text, rollback_only=False):
    method = one((match for match in METHOD.finditer(text)
                  if match.group().splitlines()[0].rstrip().endswith(SIGNATURE)), "native ABI method")
    body, state = transform_method(method.group(), rollback_only)
    output = text[:method.start()] + body + text[method.end():]
    return output, state


def patch(decoded, record, rollback_only=False):
    decoded, record = Path(decoded), Path(record)
    target = one(decoded.glob("smali*/" + CLASS), "PackageAbiHelperImpl class across DEX files")
    text = target.read_bytes().decode("utf-8")
    if not re.search(r"(?m)^\.class\s+.*Lcom/android/server/pm/PackageAbiHelperImpl;\s*$", text):
        raise PatchError("Unexpected native ABI class descriptor")
    output, state = transform_text(text, rollback_only)
    relative = target.relative_to(decoded)
    root = relative.parts[0]
    if root == "smali":
        entry = "classes.dex"
    elif re.fullmatch(r"smali_classes[1-9]\d*", root) and int(root.removeprefix("smali_classes")) >= 2:
        entry = "classes" + root.removeprefix("smali_classes") + ".dex"
    else:
        raise PatchError("Unknown DEX root")
    changed = output != text
    if changed:
        target.write_bytes(output.encode("utf-8"))
    result = {"patch": "op13-tango-native-abi-filter-v1", "state": state,
              "rollback_only": rollback_only, "target": str(relative),
              "changed_entries": [entry] if changed else [],
              "translation_property": PROPERTY, "excluded_instruction_set": "arm",
              "register_count_changed": False}
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded")
    parser.add_argument("record")
    parser.add_argument("--rollback-only", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(patch(args.decoded, args.record, args.rollback_only), ensure_ascii=False))
    except (PatchError, OSError, UnicodeError) as error:
        parser.exit(1, f"Native ABI patch rejected: {error}\n")


if __name__ == "__main__":
    main()
