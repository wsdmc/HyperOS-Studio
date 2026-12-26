"""Read defined methods from the current framework DEX, without decompilation."""
import struct
import zipfile


def require_fusion_display_api(archive):
    """Require the actual display-event APIs used by the source-built observer."""
    wanted = {
        (b'Landroid/view/Display;', b'getState', b'()I'),
        (b'Landroid/hardware/display/DisplayManager;', b'getDisplay', b'(I)Landroid/view/Display;'),
        (b'Landroid/hardware/display/DisplayManager;', b'registerDisplayListener',
         b'(Landroid/hardware/display/DisplayManager$DisplayListener;Landroid/os/Handler;)V'),
    }
    found = {}
    def uleb(raw, offset):
        value = 0
        for shift in range(0, 35, 7):
            byte = raw[offset]; offset += 1; value |= (byte & 127) << shift
            if byte < 128: return value, offset
        raise RuntimeError('Invalid framework API ULEB128')
    def uint(raw, offset): return struct.unpack_from('<I', raw, offset)[0]
    with zipfile.ZipFile(archive) as source:
        if len(source.namelist()) != len(set(source.namelist())):
            raise RuntimeError('Duplicate framework ZIP entries')
        for entry in source.namelist():
            if not entry.endswith('.dex'): continue
            raw = source.read(entry)
            if len(raw) < 112 or raw[:4] != b'dex\n' or uint(raw, 32) != len(raw):
                raise RuntimeError('Invalid framework API DEX')
            strings = []
            for index in range(uint(raw, 56)):
                offset = uint(raw, uint(raw, 60) + index * 4)
                _, offset = uleb(raw, offset)
                strings.append(raw[offset:raw.index(b'\0', offset)])
            types = [strings[uint(raw, uint(raw, 68) + index * 4)] for index in range(uint(raw, 64))]
            for index in range(uint(raw, 96)):
                offset = uint(raw, 100) + index * 32
                owner = types[uint(raw, offset)]
                if owner not in {row[0] for row in wanted}: continue
                data = uint(raw, offset + 24)
                if not data: raise RuntimeError('Required display API class has no definitions')
                counts = []
                for _ in range(4): count, data = uleb(raw, data); counts.append(count)
                for _ in range(counts[0] + counts[1]):
                    _, data = uleb(raw, data); _, data = uleb(raw, data)
                for count in counts[2:]:
                    method_index = 0
                    for _ in range(count):
                        delta, data = uleb(raw, data); flags, data = uleb(raw, data); code, data = uleb(raw, data)
                        method_index += delta
                        _, proto_index, name_index = struct.unpack_from('<HHI', raw, uint(raw, 92) + method_index * 8)
                        proto = uint(raw, 76) + proto_index * 12
                        parameters = uint(raw, proto + 8)
                        args = b''.join(types[struct.unpack_from('<H', raw, parameters + 4 + j * 2)[0]]
                                        for j in range(uint(raw, parameters))) if parameters else b''
                        key = (owner, strings[name_index], b'(' + args + b')' + types[uint(raw, proto + 4)])
                        if key in wanted:
                            if key in found or not flags & 1 or flags & (8 | 1024) or not code:
                                raise RuntimeError('Display observer API is ambiguous or unimplemented: ' + repr(key))
                            found[key] = entry
    if set(found) != wanted:
        raise RuntimeError('Current framework lacks display-event API: ' + repr(wanted - set(found)))
    return {'archive': str(archive), 'methods': [b''.join(key).decode() for key in sorted(found)],
            'current_framework_validated': True, 'compile_stub_packaged': False}


def require_display_api(archive):
    def integer(raw,offset):return struct.unpack_from('<I',raw,offset)[0]
    def uleb(raw,offset):
        value=0
        for shift in range(0,35,7):
            byte=raw[offset];offset+=1;value|=(byte&127)<<shift
            if byte<128:return value,offset
        raise RuntimeError('Invalid DEX ULEB128')
    matches=[]
    with zipfile.ZipFile(archive) as source:
        if len(source.namelist())!=len(set(source.namelist())):raise RuntimeError('Duplicate framework ZIP entries')
        for entry in source.namelist():
            if not entry.endswith('.dex'):continue
            raw=source.read(entry)
            if raw[:4]!=b'dex\n' or len(raw)<112:raise RuntimeError('Invalid framework DEX')
            string_count,string_offset=struct.unpack_from('<II',raw,0x38)
            strings=[]
            for i in range(string_count):
                offset=integer(raw,string_offset+4*i);_,offset=uleb(raw,offset)
                strings.append(raw[offset:raw.index(b'\0',offset)])
            type_count,type_offset=struct.unpack_from('<II',raw,0x40)
            types=[strings[integer(raw,type_offset+4*i)] for i in range(type_count)]
            class_count,class_offset=struct.unpack_from('<II',raw,0x60)
            for i in range(class_count):
                offset=class_offset+32*i
                if types[integer(raw,offset)]!=b'Landroid/view/Display;':continue
                data=integer(raw,offset+24)
                if not data:raise RuntimeError('Display has no class data')
                counts=[]
                for _ in range(4):count,data=uleb(raw,data);counts.append(count)
                for _ in range(counts[0]+counts[1]):_,data=uleb(raw,data);_,data=uleb(raw,data)
                methods=[]
                for count in counts[2:]:
                    index=0
                    for _ in range(count):
                        diff,data=uleb(raw,data);flags,data=uleb(raw,data);code,data=uleb(raw,data);index+=diff
                        method_offset=integer(raw,0x5c)+index*8
                        _,proto_idx,name_idx=struct.unpack_from('<HHI',raw,method_offset)
                        proto=integer(raw,0x4c)+proto_idx*12
                        return_type=types[integer(raw,proto+4)]
                        params=integer(raw,proto+8)
                        params_count=integer(raw,params) if params else 0
                        if strings[name_idx]==b'getUniqueId' and return_type==b'Ljava/lang/String;' and params_count==0:
                            methods.append({'flags':flags,'code':code})
                if len(methods)!=1 or not methods[0]['flags']&1 or methods[0]['flags']&8 or not methods[0]['code']:
                    raise RuntimeError('Current Display.getUniqueId() must be one implemented public instance method')
                matches.append(entry)
    if len(matches)!=1:raise RuntimeError('Current framework does not uniquely define Display.getUniqueId()')
    return {'archive':str(archive),'entry':matches[0],'method':'Landroid/view/Display;->getUniqueId()Ljava/lang/String;',
            'current_framework_validated':True,'compile_stub_packaged':False}
