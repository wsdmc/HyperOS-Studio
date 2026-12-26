"""Set only the typed versionCode in the current raw Android manifest."""
from pathlib import Path
import argparse
import json
import struct

MAX_VERSION_CODE = 2147483647
NO_INDEX = 0xFFFFFFFF
ANDROID_URI = "http://schemas.android.com/apk/res/android"


def chunk(data, offset, limit):
    if offset + 8 > limit:
        raise RuntimeError("Truncated Android XML chunk")
    kind, header, size = struct.unpack_from("<HHI", data, offset)
    if header < 8 or size < header or offset + size > limit or size % 4:
        raise RuntimeError("Invalid Android XML chunk boundaries")
    return kind, header, size


def strings(data, start, header, size):
    if header != 28:
        raise RuntimeError("Unknown Android string pool header")
    count, styles, flags, string_start, style_start = struct.unpack_from("<IIIII", data, start + 8)
    indexes_end = header + 4 * (count + styles)
    string_end = style_start or size
    if flags & ~0x101 or indexes_end > string_start or not string_start <= string_end <= size:
        raise RuntimeError("Invalid Android string pool layout")
    if bool(styles) != bool(style_start):
        raise RuntimeError("Invalid Android string styles")
    limit = start + string_end

    def length(at, wide):
        unit = 2 if wide else 1
        if at + unit > limit:
            raise RuntimeError("Truncated Android string length")
        value = struct.unpack_from("<H", data, at)[0] if wide else data[at]
        at += unit
        high = 0x8000 if wide else 0x80
        if value & high:
            if at + unit > limit:
                raise RuntimeError("Truncated extended Android string length")
            other = struct.unpack_from("<H", data, at)[0] if wide else data[at]
            value = ((value & (high - 1)) << (16 if wide else 8)) | other
            at += unit
        return value, at

    result = []
    for index in range(count):
        relative = struct.unpack_from("<I", data, start + header + 4 * index)[0]
        at = start + string_start + relative
        if not start + string_start <= at < limit:
            raise RuntimeError("Android string offset out of bounds")
        wide = not flags & 0x100
        units, at = length(at, wide)
        octets, at = (units * 2, at) if wide else length(at, False)
        end = at + octets
        terminator = 2 if wide else 1
        if end + terminator > limit or data[end:end + terminator] != bytes(terminator):
            raise RuntimeError("Unterminated Android string")
        text = data[at:end].decode("utf-16-le" if wide else "utf-8", errors="strict")
        if len(text.encode("utf-16-le")) // 2 != units:
            raise RuntimeError("Android string length disagrees")
        result.append(text)
    return result


def locate(data):
    kind, header, size = chunk(data, 0, len(data))
    if kind != 3 or header != 8 or size != len(data):
        raise RuntimeError("Expected a complete binary Android XML manifest")
    pool = resources = None
    active_namespaces, elements = [], []
    root_seen, root_closed, selected, package_seen = False, False, None, False
    offset = header

    def string(index):
        if pool is None or not 0 <= index < len(pool):
            raise RuntimeError("Android XML string index out of bounds")
        return pool[index]

    while offset < size:
        kind, head, length = chunk(data, offset, size)
        if kind == 1:
            if pool is not None or root_seen:
                raise RuntimeError("Duplicate or misplaced Android string pool")
            pool = strings(data, offset, head, length)
        elif kind == 0x180:
            if head != 8 or resources is not None or root_seen or pool is None or (length - head) // 4 > len(pool):
                raise RuntimeError("Invalid Android XML resource map")
            resources = list(struct.unpack_from("<" + "I" * ((length - head) // 4), data, offset + head))
        elif kind in (0x100, 0x101):
            if head != 16 or length != 24:
                raise RuntimeError("Unknown Android XML namespace shape")
            prefix, uri = struct.unpack_from("<II", data, offset + head)
            string(prefix); string(uri)
            pair = (prefix, uri, len(elements))
            if kind == 0x100:
                if root_closed:
                    raise RuntimeError("Namespace declared after manifest root")
                active_namespaces.append(pair)
            elif not active_namespaces or active_namespaces.pop() != pair:
                raise RuntimeError("Unbalanced Android XML namespace")
        elif kind == 0x102:
            if head != 16 or length < 36 or pool is None or resources is None or root_closed:
                raise RuntimeError("Unknown Android XML element shape")
            ns, name, attribute_start, attribute_size, count, id_index, class_index, style_index = struct.unpack_from("<IIHHHHHH", data, offset + head)
            element_name = string(name)
            if ns != NO_INDEX:
                string(ns)
            if attribute_start != 20 or attribute_size != 20 or any(index > count for index in (id_index, class_index, style_index)):
                raise RuntimeError("Unknown Android XML attribute layout")
            attributes = offset + head + attribute_start
            if attributes + attribute_size * count != offset + length:
                raise RuntimeError("Invalid Android XML attribute array")
            is_root = not elements
            if is_root:
                if root_seen or element_name != "manifest" or ns != NO_INDEX:
                    raise RuntimeError("Expected exactly one manifest root")
                root_seen = True
            seen = set()
            for index in range(count):
                at = attributes + attribute_size * index
                attr_ns, attr_name, raw, value_size, zero, value_type, value = struct.unpack_from("<IIIHBBI", data, at)
                attr_text = string(attr_name)
                if attr_ns != NO_INDEX:
                    namespace = string(attr_ns)
                    if not any(uri == attr_ns for _, uri, _ in active_namespaces):
                        raise RuntimeError("Android attribute namespace is not active")
                else:
                    namespace = None
                if (namespace, attr_text) in seen or value_size != 8 or zero:
                    raise RuntimeError("Duplicate or malformed Android XML attribute")
                seen.add((namespace, attr_text))
                if raw != NO_INDEX:
                    string(raw)
                if value_type == 3:
                    string(value)
                if is_root and attr_text == "package" and namespace is None:
                    if package_seen or value_type != 3 or not string(value):
                        raise RuntimeError("Invalid manifest package")
                    package_seen = True
                resource = resources[attr_name] if attr_name < len(resources) else 0
                if is_root and (attr_text == "versionCode" or resource == 0x0101021B):
                    if selected is not None or attr_text != "versionCode" or resource != 0x0101021B or namespace != ANDROID_URI:
                        raise RuntimeError("Ambiguous manifest versionCode identity")
                    if raw != NO_INDEX or value_type not in (0x10, 0x11) or not 1 <= value <= MAX_VERSION_CODE:
                        raise RuntimeError("Unsupported manifest versionCode typed value")
                    selected = at + 16, value
            elements.append((ns, name))
        elif kind == 0x103:
            if head != 16 or length != 24 or not elements:
                raise RuntimeError("Invalid Android XML end element")
            ns, name = struct.unpack_from("<II", data, offset + head)
            if elements.pop() != (ns, name):
                raise RuntimeError("Unbalanced Android XML element")
            if not elements:
                root_closed = True
        else:
            raise RuntimeError("Unsupported Android manifest chunk type")
        offset += length
    if not root_seen or not root_closed or not package_seen or elements or active_namespaces or selected is None:
        raise RuntimeError("Incomplete Android manifest or missing versionCode")
    return selected


def apply(session, report, port=None, verify_only=False):
    session, report = Path(session), Path(report)
    manifest = session / "decoded/AndroidManifest.xml"
    before = manifest.read_bytes()
    at, code = locate(before)
    changed = code != MAX_VERSION_CODE
    if verify_only and changed:
        raise RuntimeError("Packaged APK versionCode is not the requested maximum")
    if changed:
        after = bytearray(before)
        struct.pack_into("<I", after, at, MAX_VERSION_CODE)
        if locate(after) != (at, MAX_VERSION_CODE):
            raise RuntimeError("Updated manifest failed versionCode verification")
        manifest.write_bytes(after)
        entries = session / "changed.entries"
        selected = set(entries.read_text().splitlines()) if entries.exists() else set()
        selected.add("AndroidManifest.xml")
        entries.write_text("\n".join(sorted(selected)) + "\n")
    report.mkdir(parents=True, exist_ok=True)
    result = {"previous_versionCode": code, "versionCode": MAX_VERSION_CODE, "changed": changed,
              "versionName_preserved": True, "other_manifest_content_preserved": True,
              "other_manifest_bytes_preserved": True,
              "method": "current binary XML namespace/resource-id/typed integer lookup; four data bytes only",
              "purpose": "reject ordinary lower-version application updates",
              "same_version_or_forced_downgrade_blocked": False}
    (report / "version-code.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--port", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(apply(args.session, args.record, args.port, args.verify_only)))
