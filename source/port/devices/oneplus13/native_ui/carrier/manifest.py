"""Read the necessary package and process attributes from Android binary XML."""
import struct

from apkio import require


def identity(b):
    def h(at):
        return struct.unpack_from("<H", b, at)[0]

    def u(at):
        return struct.unpack_from("<I", b, at)[0]

    require(len(b) >= 8 and h(0) == 3 and u(4) == len(b), "Bad binary AndroidManifest.xml")
    off = h(2)
    strings = None
    package = None
    processes = set()
    majors = []
    resource_ids = None
    while off < len(b):
        kind, head, size = struct.unpack_from("<HHI", b, off)
        require(size >= head >= 8 and off + size <= len(b), "Invalid binary XML chunk")
        if kind == 1:
            require(strings is None and head >= 28, "Duplicate/invalid XML string pool")
            count, flags, start = u(off+8), u(off+16), off+u(off+20)
            require(off+head+4*count <= off+size and start <= off+size, "Bad XML string offsets")
            strings = []
            utf8 = flags & 0x100
            for i in range(count):
                pos = start + u(off+head+4*i)
                def length(p):
                    v = b[p] if utf8 else h(p)
                    if utf8:
                        return (((v & 127) << 8) + b[p+1], p+2) if v & 128 else (v, p+1)
                    return (((v & 32767) << 16) + h(p+2), p+4) if v & 32768 else (v, p+2)
                n, pos = length(pos)
                if utf8:
                    n, pos = length(pos)
                else:
                    n *= 2
                require(pos+n <= off+size, "Bad XML string range")
                strings.append(b[pos:pos+n].decode("utf-8" if utf8 else "utf-16le"))
        elif kind == 0x180:
            require(resource_ids is None and head == 8 and (size-head)%4 == 0, "Invalid XML resource map")
            resource_ids = [u(p) for p in range(off+head, off+size, 4)]
        elif kind == 0x102:
            require(strings is not None and head >= 16, "Missing XML pool")
            elem = off+head
            tag = strings[u(elem+4)]
            a0, width, count = h(elem+8), h(elem+10), h(elem+12)
            require(width >= 20 and elem+a0+width*count <= off+size, "Invalid XML attributes")
            for i in range(count):
                p = elem+a0+width*i
                ns, key, value = u(p), strings[u(p+4)], u(p+8)
                rid = (resource_ids[u(p+4)] if resource_ids is not None and u(p+4) < len(resource_ids) else 0)
                if tag == "manifest" and (key == "versionCode" or rid == 0x0101021b):
                    require(key == "versionCode" and rid == 0x0101021b and ns != 0xffffffff
                            and strings[ns] == "http://schemas.android.com/apk/res/android" and value == 0xffffffff
                            and b[p+15] in (0x10, 0x11), "Ambiguous typed versionCode")
                if tag == "manifest" and (key == "versionCodeMajor" or rid == 0x1010576):
                    require(key == "versionCodeMajor" and rid == 0x1010576 and ns != 0xffffffff
                            and strings[ns] == "http://schemas.android.com/apk/res/android"
                            and value == 0xffffffff and b[p+15] in (0x10, 0x11), "Ambiguous versionCodeMajor")
                    majors.append(u(p+16))
                if value == 0xffffffff and b[p+15] == 3:
                    value = u(p+16)
                if value == 0xffffffff:
                    continue
                if tag == "manifest" and ns == 0xffffffff and key == "package":
                    require(package is None, "Duplicate package name")
                    package = strings[value]
                if key == "process" and ns != 0xffffffff and strings[ns] == "http://schemas.android.com/apk/res/android":
                    processes.add(strings[value])
        off += size
    require(package, "No manifest package")
    require(majors in ([], [0]), "Nonzero or duplicate versionCodeMajor; long-version ROM requires review")
    return package, sorted(processes)

