"""Fast, pure-Python read-only Android resources.arsc / public.xml ID resolver.

Resolves (type_name, entry_name) -> 0xPPTTEEEE directly from binary resources.arsc
(inside a decoded tree, adjacent original.archive, or APK/ZIP archive), with a
fallback to res/values/public.xml when only XML resource declarations exist.
Never mutates any file or executes external tools.
"""
from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from patch_profiles import require

_RES_STRING_POOL_TYPE = 0x0001
_RES_TABLE_TYPE = 0x0002
_RES_TABLE_PACKAGE_TYPE = 0x0200
_RES_TABLE_TYPE_TYPE = 0x0201
_UTF8_FLAG = 0x0100
_FLAG_SPARSE = 0x01
_FLAG_COMPACT = 0x02


def _normalize_query(item):
    if isinstance(item, tuple) and len(item) == 2 and all(isinstance(x, str) and x for x in item):
        return item
    if isinstance(item, str) and "/" in item:
        kind, name = item.split("/", 1)
        if kind and name and "/" not in name:
            return kind, name
    require(False, f"Invalid resource lookup key: {item!r}")


def has_resources(decoded_or_apk: Path) -> bool:
    path = Path(decoded_or_apk)
    if path.is_file():
        return True
    if path.is_dir():
        return ((path / "resources.arsc").is_file()
                or (path.parent / "original.archive").is_file()
                or (path / "res/values/public.xml").is_file())
    return False


def _chunks(data: bytes, start: int, end: int):
    while start < end:
        require(start + 8 <= end, "Truncated resources.arsc chunk header")
        kind, header, size = struct.unpack_from("<HHI", data, start)
        require(8 <= header <= size and start + size <= end, "Invalid resources.arsc chunk bounds")
        yield start, kind, header, size
        start += size


def _decode_length(data: bytes, pos: int, wide: bool):
    if wide:
        val = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if val & 0x8000:
            low = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            val = ((val & 0x7FFF) << 16) | low
        return val, pos
    val = data[pos]
    pos += 1
    if val & 0x80:
        low = data[pos]
        pos += 1
        val = ((val & 0x7F) << 8) | low
    return val, pos


def _decode_all_strings(data: bytes, pos: int) -> list[str]:
    kind, header, size = struct.unpack_from("<HHI", data, pos)
    require(kind == _RES_STRING_POOL_TYPE and header >= 28, "Invalid string pool chunk")
    count, _, flags, strings_start, _ = struct.unpack_from("<5I", data, pos + 8)
    require(header + 4 * count <= size, "String pool index table out of bounds")
    utf8 = bool(flags & _UTF8_FLAG)
    base = pos + strings_start
    end = pos + size
    offsets = struct.unpack_from(f"<{count}I", data, pos + header) if count else ()
    result = []
    for rel in offsets:
        at = base + rel
        if utf8:
            _, at = _decode_length(data, at, False)
            n, at = _decode_length(data, at, False)
            require(pos <= at and at + n + 1 <= end, "UTF-8 resource string out of bounds")
            result.append(data[at:at + n].decode("utf-8"))
        else:
            n, at = _decode_length(data, at, True)
            byte_len = n * 2
            require(pos <= at and at + byte_len + 2 <= end, "UTF-16 resource string out of bounds")
            result.append(data[at:at + byte_len].decode("utf-16le"))
    return result


def _encode_utf8_len(n: int) -> bytes:
    if n < 0x80:
        return bytes((n,))
    return bytes(((n >> 8) | 0x80, n & 0xFF))


def _find_aligned_u32_indices(table: bytes, packed_u32: bytes) -> list[int]:
    hits = []
    pos = table.find(packed_u32)
    while pos != -1:
        if (pos & 3) == 0:
            hits.append(pos >> 2)
        pos = table.find(packed_u32, pos + 1)
    return hits


def _match_pool_indices(data: bytes, pos: int, wanted_names: set[str]) -> dict[int, str]:
    """Return {string_index: name} for entries in wanted_names using C-level bytes.find."""
    kind, header, size = struct.unpack_from("<HHI", data, pos)
    require(kind == _RES_STRING_POOL_TYPE and header >= 28, "Invalid key string pool chunk")
    count, _, flags, strings_start, _ = struct.unpack_from("<5I", data, pos + 8)
    require(header + 4 * count <= size, "Key string pool index table out of bounds")
    if not wanted_names or not count:
        return {}
    utf8 = bool(flags & _UTF8_FLAG)
    base = pos + strings_start
    end = pos + size
    table = data[pos + header:pos + header + 4 * count]
    matched: dict[int, str] = {}

    if utf8:
        for name in wanted_names:
            raw = name.encode("utf-8")
            # For ASCII resource keys, char_len == byte_len; also handle non-ASCII UTF-8.
            prefix = _encode_utf8_len(len(name)) + _encode_utf8_len(len(raw)) + raw + b"\x00"
            search_pos = data.find(prefix, base, end)
            while search_pos != -1:
                rel = search_pos - base
                for idx in _find_aligned_u32_indices(table, struct.pack("<I", rel)):
                    matched[idx] = name
                search_pos = data.find(prefix, search_pos + 1, end)
        return matched

    for name in wanted_names:
        raw = name.encode("utf-16le")
        u16_len = len(raw) >> 1
        len_hdr = struct.pack("<H", u16_len) if u16_len < 0x8000 else struct.pack("<HH", (u16_len >> 16) | 0x8000, u16_len & 0xFFFF)
        needle = len_hdr + raw + b"\x00\x00"
        search_pos = data.find(needle, base, end)
        while search_pos != -1:
            rel = search_pos - base
            for idx in _find_aligned_u32_indices(table, struct.pack("<I", rel)):
                matched[idx] = name
            search_pos = data.find(needle, search_pos + 2, end)
    return matched


def _entry_key_index(data: bytes, entries_base: int, tend: int, entry_off: int, type_compact: bool) -> int:
    at = entries_base + entry_off
    require(entries_base <= at and at + 8 <= tend, "Resource entry out of bounds")
    e0, e1 = struct.unpack_from("<HH", data, at)
    if type_compact or (e1 & _FLAG_COMPACT):
        return e0
    return struct.unpack_from("<I", data, at + 4)[0]


def _resolve_from_arsc(data: bytes, wanted_pairs: set[tuple[str, str]], package_id: int) -> dict[tuple[str, str], int]:
    require(len(data) >= 12, "Truncated resources.arsc")
    kind, header, total = struct.unpack_from("<HHI", data, 0)
    require(kind == _RES_TABLE_TYPE and total == len(data), "Invalid resources.arsc header")
    wanted_by_type: dict[str, set[str]] = {}
    for tname, kname in wanted_pairs:
        wanted_by_type.setdefault(tname, set()).add(kname)
    wanted_keys = {k for _, k in wanted_pairs}
    found: dict[tuple[str, str], int] = {}

    for pkg_pos, ckind, pkg_header, pkg_size in _chunks(data, header, total):
        if ckind != _RES_TABLE_PACKAGE_TYPE:
            continue
        require(pkg_header >= 284, "Unsupported resources.arsc package header")
        pkg_num = struct.unpack_from("<I", data, pkg_pos + 8)[0]
        if pkg_num != package_id:
            continue
        type_pool_rel = struct.unpack_from("<I", data, pkg_pos + 268)[0]
        key_pool_rel = struct.unpack_from("<I", data, pkg_pos + 276)[0]
        type_id_offset = struct.unpack_from("<I", data, pkg_pos + 284)[0] if pkg_header >= 288 else 0
        type_strings = _decode_all_strings(data, pkg_pos + type_pool_rel)
        target_type_ids: dict[int, str] = {}
        for idx, tname in enumerate(type_strings):
            if tname in wanted_by_type:
                target_type_ids[idx + 1 + type_id_offset] = tname
        if not target_type_ids:
            continue
        key_matches = _match_pool_indices(data, pkg_pos + key_pool_rel, wanted_keys)
        if not key_matches:
            continue
        # Reverse map name -> set of pool indices (usually 1) for fast spot-verification
        name_to_key_idxs: dict[str, set[int]] = {}
        for kidx, kname in key_matches.items():
            name_to_key_idxs.setdefault(kname, set()).add(kidx)

        unresolved_by_type = {tname: set(knames) for tname, knames in wanted_by_type.items()}
        resolved_slots_by_type: dict[str, list[tuple[int, str]]] = {tname: [] for tname in wanted_by_type}

        for tpos, tkind, theader, tsize in _chunks(data, pkg_pos + pkg_header, pkg_pos + pkg_size):
            if tkind != _RES_TABLE_TYPE_TYPE:
                continue
            require(theader >= 20, "Invalid RES_TABLE_TYPE header")
            raw_type_id, tflags = struct.unpack_from("<BB", data, tpos + 8)
            tname = target_type_ids.get(raw_type_id)
            if tname is None:
                continue
            entry_count, entries_start = struct.unpack_from("<II", data, tpos + 12)
            tend = tpos + tsize
            entries_base = tpos + entries_start
            require(theader + 4 * entry_count <= entries_start <= tsize, "Invalid RES_TABLE_TYPE entry table")
            sparse = bool(tflags & _FLAG_SPARSE)
            type_compact = bool(tflags & _FLAG_COMPACT)

            # Fast path when all wanted entries of this type were already located in an earlier config:
            # verify existing entry_idx slots still map to the same key name in O(|wanted|).
            if not unresolved_by_type[tname] and not sparse:
                for entry_idx, expected_kname in resolved_slots_by_type[tname]:
                    if entry_idx < entry_count:
                        entry_off = struct.unpack_from("<I", data, tpos + theader + 4 * entry_idx)[0]
                        if entry_off != 0xFFFFFFFF:
                            key_idx = _entry_key_index(data, entries_base, tend, entry_off, type_compact)
                            require(key_idx in name_to_key_idxs[expected_kname],
                                    f"Conflicting key across configurations for {tname}/{expected_kname}")
                continue

            if sparse:
                pairs = [struct.unpack_from("<HH", data, tpos + theader + 4 * i) for i in range(entry_count)]
                iter_entries = [(entry_idx, off_div4 * 4) for entry_idx, off_div4 in pairs if off_div4 != 0xFFFF]
            else:
                offsets = struct.unpack_from(f"<{entry_count}I", data, tpos + theader) if entry_count else ()
                iter_entries = None

            wanted_for_t = wanted_by_type[tname]
            if iter_entries is None:
                u32 = struct.Struct("<I").unpack_from
                u16 = struct.Struct("<H").unpack_from
                max_valid = tend - entries_base - 8
                for entry_idx, entry_off in enumerate(offsets):
                    if entry_off == 0xFFFFFFFF:
                        continue
                    if entry_off > max_valid:
                        require(False, "Resource entry out of bounds")
                    at = entries_base + entry_off
                    key_idx = u16(data, at)[0] if (type_compact or (data[at + 2] & _FLAG_COMPACT)) else u32(data, at + 4)[0]
                    kname = key_matches.get(key_idx)
                    if kname is None or kname not in wanted_for_t:
                        continue
                    pair = (tname, kname)
                    res_id = (pkg_num << 24) | (raw_type_id << 16) | entry_idx
                    prev = found.get(pair)
                    require(prev is None or prev == res_id,
                            f"Conflicting resource IDs for {tname}/{kname}: {hex(prev or 0)} vs {hex(res_id)}")
                    if prev is None:
                        found[pair] = res_id
                        unresolved_by_type[tname].discard(kname)
                        resolved_slots_by_type[tname].append((entry_idx, kname))
            else:
                for entry_idx, entry_off in iter_entries:
                    key_idx = _entry_key_index(data, entries_base, tend, entry_off, type_compact)
                    kname = key_matches.get(key_idx)
                    if kname is None or kname not in wanted_for_t:
                        continue
                    pair = (tname, kname)
                    res_id = (pkg_num << 24) | (raw_type_id << 16) | entry_idx
                    prev = found.get(pair)
                    require(prev is None or prev == res_id,
                            f"Conflicting resource IDs for {tname}/{kname}: {hex(prev or 0)} vs {hex(res_id)}")
                    if prev is None:
                        found[pair] = res_id
                        unresolved_by_type[tname].discard(kname)
                        resolved_slots_by_type[tname].append((entry_idx, kname))
    return found


def _resolve_from_public_xml(public_xml: Path, wanted_pairs: set[tuple[str, str]], package_id: int) -> dict[tuple[str, str], int]:
    root = ET.fromstring(public_xml.read_bytes())
    require(root.tag == "resources", "Invalid res/values/public.xml root")
    found: dict[tuple[str, str], int] = {}
    for elem in root:
        if elem.tag != "public":
            continue
        tname = elem.attrib.get("type")
        kname = elem.attrib.get("name")
        raw_id = elem.attrib.get("id")
        if not tname or not kname or not raw_id:
            continue
        pair = (tname, kname)
        if pair not in wanted_pairs:
            continue
        res_id = int(raw_id, 16)
        if (res_id >> 24) != package_id:
            continue
        prev = found.get(pair)
        require(prev is None or prev == res_id,
                f"Conflicting public.xml IDs for {tname}/{kname}")
        found[pair] = res_id
    return found


def _load_arsc_bytes(target: Path) -> bytes | None:
    if target.is_file():
        if target.name.endswith(".arsc"):
            return target.read_bytes()
        with zipfile.ZipFile(target) as zf:
            require("resources.arsc" in zf.namelist(), f"Archive has no resources.arsc: {target}")
            return zf.read("resources.arsc")
    require(target.is_dir(), f"Resource source does not exist: {target}")
    direct = target / "resources.arsc"
    archive = target.parent / "original.archive"
    if archive.is_file():
        with zipfile.ZipFile(archive) as zf:
            require("resources.arsc" in zf.namelist(), f"original.archive missing resources.arsc: {archive}")
            arsc = zf.read("resources.arsc")
        if direct.is_file():
            require(direct.read_bytes() == arsc, "Decoded resources.arsc differs from original.archive")
        return arsc
    if direct.is_file():
        return direct.read_bytes()
    return None


def resolve_resource_ids(decoded_or_apk: Path, names, *, package_id: int = 0x7F) -> dict:
    """Resolve resource identifiers for `(type_name, entry_name)` or `'type/name'` keys.

    Returns a dictionary keyed by the caller's exact input items mapping to `int`
    resource IDs (e.g. `0x7f1208c3`). Fails closed if any requested item is missing.
    """
    items = list(names)
    key_map = {item: _normalize_query(item) for item in items}
    wanted_pairs = set(key_map.values())
    if not wanted_pairs:
        return {}
    target = Path(decoded_or_apk)
    arsc = _load_arsc_bytes(target)
    if arsc is not None:
        resolved = _resolve_from_arsc(arsc, wanted_pairs, package_id)
    else:
        public_xml = target / "res/values/public.xml"
        require(public_xml.is_file(), f"Neither resources.arsc/original.archive nor public.xml found in {target}")
        resolved = _resolve_from_public_xml(public_xml, wanted_pairs, package_id)
    missing = sorted(f"{t}/{k}" for t, k in (wanted_pairs - resolved.keys()))
    require(not missing, "Missing required resource IDs: " + ", ".join(missing))
    return {item: resolved[pair] for item, pair in key_map.items()}
