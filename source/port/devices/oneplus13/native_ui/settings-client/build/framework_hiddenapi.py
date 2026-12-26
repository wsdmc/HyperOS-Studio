"""Round-trip OEM hidden-API metadata on DEX 039/040; reject unrelated member edits."""
import hashlib
import struct
import zlib
from settings_framework import OWNER, IMPL, FILTER, PRED


class DexLayout(ValueError):
    pass


def require(ok, text):
    if not ok:
        raise DexLayout(text)


def vuint(data, off):
    val = 0
    for shift in range(0, 35, 7):
        val |= (data[off] & 127) << shift
        off += 1
        if data[off - 1] < 128:
            return val, off
    raise DexLayout('invalid ULEB')


def enc(value):
    out = bytearray()
    while value >= 128:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)
    return out


def added_policy():
    def key(sig):
        nm, rest = sig.split('(', 1)
        return OWNER.encode(), nm.encode(), ('(' + rest).encode()
    return {key(IMPL): (2, 2, 2), key(FILTER): (2, 10, 2), key(PRED): (2, 10, 2)}


class Metadata:
    def __init__(self, data):
        self.data = data
        self.u = lambda p: struct.unpack_from('<I', data, p)[0]
        self.h = lambda p: struct.unpack_from('<H', data, p)[0]
        u, h = self.u, self.h
        require(data[:8] in (b'dex\n039\0', b'dex\n040\0') and
                u(32) == len(data) and u(36) == 112 and u(40) == 0x12345678 and
                u(104) + u(108) == len(data), 'unsupported framework DEX header')
        require(data[12:32] == hashlib.sha1(data[32:]).digest() and
                u(8) == zlib.adler32(data[12:]), 'invalid input DEX header integrity')
        pairs = [struct.unpack_from('<II', data, p) for p in (56, 64, 72, 80, 88, 96)]
        strings = []
        for i in range(pairs[0][0]):
            _, start = vuint(data, u(pairs[0][1] + i * 4))
            strings.append(data[start:data.index(b'\0', start)])
        ts = [strings[u(pairs[1][1] + i * 4)] for i in range(pairs[1][0])]
        protos = []
        for i in range(pairs[2][0]):
            base = pairs[2][1] + i * 12
            par = u(base + 8)
            args = b''.join(ts[h(par + 4 + j * 2)] for j in range(u(par))) if par else b''
            protos.append(b'(' + args + b')' + ts[u(base + 4)])
        ids = []
        for kind in (3, 4):
            group = []
            for i in range(pairs[kind][0]):
                cls, typ, name = struct.unpack_from('<HHI', data, pairs[kind][1] + 8*i)
                group.append((ts[cls], strings[name], b':' + ts[typ] if kind == 3 else protos[typ]))
            ids.append(group)
        mp = self.map_off = u(52)
        self.map_rows = [struct.unpack_from('<HHII', data, mp + 4 + i*12) for i in range(u(mp))]
        hits = [o for t, _, n, o in self.map_rows if t == 0xf000 and n == 1]
        require(len(hits) == 1, 'expected one hiddenapi section')
        self.start = start = hits[0]
        self.size = size = u(start)
        count, defs = pairs[5]
        require(size >= 4 + 4 * count and start + size <= len(data), 'bad hiddenapi section size')
        offsets = [u(start+4 + i*4) for i in range(count)]
        present = [o for o in offsets if o]
        require(present == sorted(set(present)) and (not present or
                (present[0] >= 4+4*count and present[-1] < size)), 'bad hiddenapi class offsets')
        ends = dict(zip(present, present[1:]+[size]))
        self.classes, self.order, self.members = [], [], {}
        for i in range(count):
            cls = ts[u(defs + i*32)]
            self.classes.append(cls)
            entries = []
            self.order.append(entries)
            p = u(defs + i*32 + 24)
            q = start + offsets[i] if offsets[i] else 0
            if p:
                sizes = []
                for _ in range(4):
                    n, p = vuint(data, p)
                    sizes.append(n)
                for group, n in enumerate(sizes):
                    idx = 0
                    for _ in range(n):
                        delta, p = vuint(data, p)
                        idx += delta
                        access, p = vuint(data, p)
                        if group >= 2:
                            _, p = vuint(data, p)
                        key = ids[group >> 1][idx]
                        require(key[0] == cls and key not in self.members, 'invalid or duplicate member')
                        val = 0
                        if q:
                            val, q = vuint(data, q)
                        self.members[key] = val, access, group
                        entries.append(key)
            require(not q or q == start + ends[offsets[i]], 'class flags do not span the exact member list')
        require(len(set(self.classes)) == len(self.classes), 'duplicate class')


def restore(original, rebuilt):
    src, dst = Metadata(original), Metadata(rebuilt)
    added = added_policy()
    require(set(src.classes) == set(dst.classes) and
            src.members.keys() | added.keys() == dst.members.keys() and
            src.members.keys().isdisjoint(added) and
            all(dst.members[k] == v for k, v in added.items()), 'unexpected class or member addition/removal')
    require(all(v[1:] == dst.members[k][1:] for k, v in src.members.items()), 'existing member access/group changed')
    expected = src.members | added
    # Only replace a terminal hiddenapi item followed by aligned map_list. The
    # original DEX may use a different order; no data offsets before this item move.
    require(dst.map_rows[-2:] == [(0xf000, 0, 1, dst.start), (0x1000, 0, 1, dst.map_off)] and
            (dst.start + dst.size + 3) & ~3 == dst.map_off and
            dst.map_off + 4 + 12*len(dst.map_rows) == len(rebuilt), 'unrecognized rebuilt terminal section layout')
    h = bytearray(4 + 4*len(dst.classes))
    for i, keys in enumerate(dst.order):
        vals = [expected[k][0] for k in keys]
        if any(vals):
            struct.pack_into('<I', h, 4+4*i, len(h))
            for val in vals:
                h.extend(enc(val))
    struct.pack_into('<I', h, 0, len(h))
    out = bytearray(rebuilt[:dst.start]) + h
    out.extend(b'\0' * (-len(out) % 4))
    map_off = len(out)
    out += rebuilt[dst.map_off:]
    struct.pack_into('<I', out, map_off + 4 + (len(dst.map_rows)-1)*12 + 8, map_off)
    struct.pack_into('<I', out, 52, map_off)
    struct.pack_into('<I', out, 32, len(out))
    struct.pack_into('<I', out, 104, len(out) - dst.u(108))
    out[12:32] = hashlib.sha1(out[32:]).digest()  # DEX header format fields, not external hashes
    struct.pack_into('<I', out, 8, zlib.adler32(out[12:]))
    out = bytes(out)
    verified = Metadata(out)
    require(verified.classes == dst.classes and verified.members == expected, 'final raw member comparison failed')
    changed = sum(v[0] != dst.members[k][0] for k, v in src.members.items())
    print(f'Framework policy: restored {changed} raw flags; preserved {len(src.members)} existing members; '
          'three exact private blacklist helpers')
    return out
