"""Redirect the two Apollo config literals in this build's 64-bit SDM library."""
import re
import struct
import xml.etree.ElementTree as ET

from configuration import property_rows
from elf.patch import ELF, require, signed

TARGET = 'vendor/lib64/libsdmcore.so'
PANEL_KEY = 'DISPLAYFEATURE_APOLLO_PANEL_XML'
PARSER = '_ZN7android15ApolloXmlParser12parseXmlFileEv'
OLD = b'/my_product/vendor/etc/'
# This parser copies fixed widths; a shorter C string plus NUL padding truncates the suffix.
NEW = b'/vendor/etc/'.ljust(len(OLD), b'/')
SUFFIXES = (b'display_apollo_list_', b'display_apollo_list')


def locate(elf, suffix):
    """One complete literal in the whole ELF, inside file-backed, read-only .rodata."""
    matches = []
    for prefix in (OLD, NEW):
        word = prefix + suffix + b'\0'
        count = elf.raw.count(word)
        require(count <= 1, 'Ambiguous Apollo literal: ' + repr(word))
        if not count:
            continue
        off = elf.raw.index(word)
        require(off > 0 and elf.raw[off-1] == 0, 'Unbounded Apollo literal: ' + repr(word))
        section = elf.section('.rodata')
        require(section['type'] == 1 and section['flags'] & 7 == 2 and
                section['offset'] <= off-1 and off+len(word) <= section['offset']+section['size'],
                'Apollo literal outside allocated read-only .rodata')
        addr = section['addr'] + off - section['offset']
        loads = [s for s in elf.segments if s['type'] == 1 and s['offset'] <= off-1
                 and off+len(word) <= s['offset']+s['filesz']]
        require(len(loads) == 1 and loads[0]['flags'] == 4 and
                loads[0]['addr'] + off - loads[0]['offset'] == addr and
                elf.offset(addr-1, len(word)+1) == off-1, 'Apollo literal not in one R-only LOAD')
        matches.append((prefix, off, addr))
    require(len(matches) == 1, 'Missing or mixed old/new Apollo literal: ' + suffix.decode())
    return matches[0]


def parser_code(elf):
    symbol = elf.symbol(PARSER)
    pc, size = symbol['addr'], symbol['size']
    require(symbol['info'] & 15 == 2 and pc % 4 == 0 and size > 0 and size % 4 == 0,
            'Invalid ApolloXmlParser::parseXmlFile function')
    code = elf.slice(elf.offset(pc, size, executable=True), size)
    return pc, [word for word, in struct.iter_unpack('<I', code)]


def references(pc, words, addresses):
    """Resolve direct ADR and adjacent ADRP/ADD references to any selected VA."""
    refs = []
    for i, w in enumerate(words):
        kind = w & 0x9f000000
        rd = w & 31
        delta = signed((((w >> 5) & 0x7ffff) << 2) | ((w >> 29) & 3), 21)
        at = pc + 4*i
        if kind == 0x10000000 and at + delta in addresses:  # ADR
            refs.append((at + delta, i, rd))
        if kind != 0x90000000 or i+1 >= len(words):
            continue
        add = words[i+1]  # ADRP Xn; ADD Xd,Xn,#lo12
        target = (at & ~4095) + (delta << 12) + ((add >> 10) & 4095)
        if add & 0xffc00000 == 0x91000000 and (add >> 5) & 31 == rd and target in addresses:
            refs.append((target, i+1, add & 31))
    return refs


def verify_reader(pc, words, addr, width):
    """Locate this literal's address and the reviewed 32-byte + 16-byte tail reads."""
    refs = [(i, rd) for _, i, rd in references(pc, words, {addr})]
    require(len(refs) == 1, 'Missing/ambiguous Apollo parser reference to ' + hex(addr))
    first, reg = refs[0]
    require(19 <= reg <= 28, 'Unknown Apollo literal register lifetime')
    # Fixed-width ARM64 copy: LDP Q?,Q?,[base]; LDUR Q?,[base,#width-16];
    # a matching STRB WZR,[dest,#width] terminates the string. A changed reader stops the patch.
    copies = []
    for i in range(first+1, len(words)):
        w = words[i]
        if w & 0xffff8000 != 0xad400000 or (w >> 5) & 31 != reg:
            continue
        window = words[i+1:i+17]
        tails = [v for v in window if v & 0xffe00c00 == 0x3cc00000 and
                 (v >> 5) & 31 == reg and signed((v >> 12) & 511, 9) == width-16]
        ends = [v for v in window if v & 0xffc0001f == 0x3900001f and (v >> 10) & 4095 == width]
        if len(tails) == len(ends) == 1:
            copies.append(i)
    require(len(copies) == 1, 'Unreviewed Apollo fixed-width read for ' + hex(addr))
    return {'reference_va': hex(pc+4*first), 'copy_va': hex(pc+4*copies[0])}


def patch(raw):
    elf = ELF(raw)
    require(elf.header[0] == 3, 'Expected AArch64 shared library (ET_DYN)')
    pc, words = parser_code(elf)
    hits = [locate(elf, suffix) for suffix in SUFFIXES]
    require(hits[0][0] == hits[1][0], 'Apollo paths are partially patched')
    info = []
    for suffix, (prefix, off, addr) in zip(SUFFIXES, hits):
        width = len(prefix) + len(suffix)
        info.append({'literal': suffix.decode(), 'offset': off, 'width': width,
                     **verify_reader(pc, words, addr, width)})
    expected = sorted((hit[2], int(row['reference_va'], 16)) for hit, row in zip(hits, info))
    observed = []
    addresses = {addr for addr, _ in expected}
    for seg in elf.segments:
        if seg['type'] == 1 and seg['flags'] & 1:
            size = seg['filesz'] & ~3
            ops = [v for v, in struct.iter_unpack('<I', elf.slice(seg['offset'], size))]
            observed.extend((addr, seg['addr']+4*i) for addr, i, _ in references(seg['addr'], ops, addresses))
    require(sorted(observed) == expected, 'Unexpected shared direct reference to an Apollo literal')
    if hits[0][0] == NEW:
        return raw, 'already-patched', info
    out = bytearray(raw)
    for _, off, _ in hits:
        out[off:off+len(OLD)] = NEW
    return bytes(out), 'patched', info


def stage_apollo_paths(stage, profile, coloros):
    name = property_rows(profile.read_text(encoding='utf-8'), (PANEL_KEY,)).get(PANEL_KEY)
    if name is None:
        return {'status': 'not-selected'}
    if not re.fullmatch(r'display_apollo_list_[A-Za-z0-9_]+\.xml', name):
        raise ValueError('Invalid Apollo panel filename in display profile')
    target = stage.target(TARGET)
    if not target.exists():
        stage.warnings.append('缺少 ' + TARGET + '；跳过 Apollo 路径修复')
        return {'status': 'missing-target', 'target': TARGET}
    require(TARGET not in stage.files, 'Conflicting staged libsdmcore.so candidate')
    xml_rel = 'vendor/etc/' + name
    require(xml_rel not in stage.files, 'Conflicting staged Apollo panel XML')
    xml = stage.target(xml_rel)
    require(xml.is_file(), 'Missing merged Apollo panel XML: ' + xml_rel)
    stock = stage.observe_external(coloros / 'my_product/vendor/etc' / name)
    data = xml.read_bytes()
    require(data == stock.read_bytes(), 'Merged Apollo panel XML differs from current ColorOS: ' + name)
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise ValueError('Invalid Apollo panel XML: ' + name) from error
    require(root.tag == 'filter-conf' and len(root.findall('filter-name')) == 1 and
            (root.findtext('filter-name') or '').strip() == 'display_apollo_list' and
            (root.findtext('isOpen') or '').strip() == '1' and
            root.find("./Levels[@apollo='primary']/Level") is not None,
            'Unsupported/inactive Apollo primary calibration: ' + name)
    after, status, windows = patch(target.read_bytes())
    if status == 'patched':
        stage.file(TARGET, after, 'Redirect the current Apollo parser to its merged vendor panel XML')
    return {'status': status, 'target': TARGET, 'panel_xml': xml_rel, 'reader': PARSER, 'literals': windows}
