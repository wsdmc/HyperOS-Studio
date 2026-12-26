"""Read exact DEX class/method definitions for the required framework API."""
import struct
import zipfile


def registry_api(framework):
    wanted = {'getInstance': ((), 'Landroid/view/WindowManagerGlobal;', True),
              'getWindowViews': ((), 'Ljava/util/ArrayList;', False)}
    found = []
    with zipfile.ZipFile(framework) as archive:
        for entry in archive.namelist():
            if not entry.endswith('.dex'):
                continue
            data = archive.read(entry)
            if not data.startswith(b'dex\n'):
                raise ValueError('Invalid framework DEX')
            def u32(offset):
                return struct.unpack_from('<I', data, offset)[0]
            def uleb(offset):
                value = 0
                for shift in range(0, 35, 7):
                    byte = data[offset]
                    offset += 1
                    value |= (byte & 127) << shift
                    if not byte & 128:
                        return value, offset
                raise ValueError('Invalid ULEB128')
            strings = []
            for index in range(u32(56)):
                _, offset = uleb(u32(u32(60) + 4 * index))
                strings.append(data[offset:data.index(0, offset)].decode('utf-8', 'replace'))
            types = [strings[u32(u32(68) + 4 * index)] for index in range(u32(64))]
            target = 'Landroid/view/WindowManagerGlobal;'
            for index in range(u32(96)):
                offset = u32(100) + index * 32
                if types[u32(offset)] != target:
                    continue
                if not u32(offset + 4) & 1:
                    raise ValueError('WindowManagerGlobal is not public')
                cursor = u32(offset + 24)
                sizes = []
                for _ in range(4):
                    value, cursor = uleb(cursor)
                    sizes.append(value)
                for _ in range(sizes[0] + sizes[1]):
                    _, cursor = uleb(cursor)
                    _, cursor = uleb(cursor)
                members = {}
                for count in sizes[2:]:
                    method_index = 0
                    for _ in range(count):
                        delta, cursor = uleb(cursor)
                        flags, cursor = uleb(cursor)
                        _, cursor = uleb(cursor)
                        method_index += delta
                        owner, proto, name_id = struct.unpack_from('<HHI', data, u32(92) + method_index * 8)
                        name = strings[name_id]
                        if name not in wanted:
                            continue
                        proto_offset = u32(76) + 12 * proto
                        ret = types[u32(proto_offset + 4)]
                        params_offset = u32(proto_offset + 8)
                        params = () if not params_offset else tuple(types[struct.unpack_from('<H', data, params_offset + 4 + 2 * n)[0]] for n in range(u32(params_offset)))
                        if (params, ret, bool(flags & 8)) == wanted[name] and flags & 1 and types[owner] == target:
                            members[name] = {'public': True, 'static': bool(flags & 8), 'return': ret}
                if set(members) != set(wanted):
                    raise ValueError('Exact public WindowManager registry methods unavailable')
                found.append({'dex': entry, 'class': target, 'methods': members})
    if len(found) != 1:
        raise ValueError('WindowManagerGlobal definition must be unique')
    return found[0]
